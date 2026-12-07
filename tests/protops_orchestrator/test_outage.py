"""A short API outage must not fail a running shard or write a page twice."""

import pytest

from protops_core import ScoreValue, SequenceRecord
from protops_db.models import Score
from protops_orchestrator import Orchestrator
from protops_wire.errors import Unavailable
from protops_wire.patient import PatientPort
from sqlalchemy import func, select
from tests.support.ports import port_on, runner_on

from .conftest import ENDPOINT, FakeCompute, ScriptedClient, page

pytestmark = pytest.mark.integration


class LosesTheAnswer:
    """The server does the work and the answer never arrives: the nastiest outage for exactly-once."""

    def __init__(self, inner, lose):
        self.inner, self.lose, self.calls = inner, lose, {}

    def __getattr__(self, name):
        method = getattr(self.inner, name)

        def call(*args, **kwargs):
            self.calls[name] = self.calls.get(name, 0) + 1
            result = method(*args, **kwargs)
            if name in self.lose and self.calls[name] <= self.lose[name]:
                raise Unavailable(f"{name}: the answer was lost")
            return result
        return call


def test_a_page_whose_answer_was_lost_is_sent_again_and_written_once(db_session, storage, refs, running_run):
    port = port_on(db_session, storage, running_run.id)
    shard = running_run.shards[0]
    runner = runner_on(port, shard.id)
    flaky = LosesTheAnswer(port, {"accept_page": 2, "shard_state": 1, "finish_shard": 1})
    patient = PatientPort(flaky, sleep=lambda s: None)
    client = ScriptedClient([page([SequenceRecord(item_id="1", scores=[ScoreValue("length", 8.0)])], "1", total=2),
                             page([SequenceRecord(item_id="2", scores=[ScoreValue("length", 6.0)])], "2", done=True, total=2)])

    status = Orchestrator(patient, storage, FakeCompute(client), shard.id, ENDPOINT, runner_id=runner,
                          sleep=lambda s: None).run()

    assert status == "succeeded"
    assert db_session.scalar(select(func.count()).select_from(Score)) == 2   # each score once, despite the resends
    assert flaky.calls["accept_page"] >= 4                                    # two pages, the first sent three times
    assert client.since_calls == ["0", "1"]                                   # the model was not asked again for a lost answer
