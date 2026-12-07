"""Fakes for orchestrator tests: a scripted model container and compute."""

import pytest

from protops_db import kinds
from protops_db.models import RunInput, SequenceRow
from protops_db.runs import InputItem, add_run_inputs, create_run, set_run_status
from protops_db.workloads import create_shard, set_shard_status
from protops_model_harness.contract import ResultsPage
from protops_storage.local import LocalStorage

ENDPOINT = "http://model:8000"


class ScriptedClient:
    """Answers /results from a list of canned pages, recording each `since`."""

    def __init__(self, pages):
        self.pages = list(pages)
        self.since_calls = []

    def results(self, since):
        self.since_calls.append(since)
        page = self.pages.pop(0)
        if isinstance(page, Exception):
            raise page
        return page


class FakeCompute:
    def __init__(self, client, provider=None):
        self.client, self.provider = client, provider
        self.client_factory = lambda url: client
        self.torn_down = []

    def teardown(self, job_id):
        self.torn_down.append(job_id)


def page(items, next_cursor, done=False, produced=None, total=None) -> ResultsPage:
    return ResultsPage(items=items, next_cursor=next_cursor, done=done,
                       produced_count=produced if produced is not None else int(next_cursor), total_expected=total)


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(str(tmp_path))


@pytest.fixture
def refs(db_session):
    rows = [SequenceRow.new_reference(s, source="test") for s in ("MKTAYIAK", "GGGGSS")]
    db_session.add_all(rows)
    db_session.flush()
    return rows


@pytest.fixture
def running_run(db_session, refs):
    """A running score run over `refs`: input items "1" and "2" (IPT-n rows in `run_inputs`), with
    its one running shard (`run.shards[0]`, what the orchestrator drives)."""
    run = create_run(db_session, model_name="mock", model_version="0.1.0", task="score", params={})
    add_run_inputs(db_session, run.id,
                   [InputItem(str(n), ((kinds.SEQUENCE, ref.id),)) for n, ref in enumerate(refs, start=1)])
    set_run_status(db_session, run.id, "running")
    set_shard_status(db_session, create_shard(db_session, run.id, shard_index=0).id, "running")
    db_session.flush()
    return run

def item_of(session, row) -> str | None:
    """The model's item id (`run_inputs.item`) an output came out of, via its `input_item_id`."""
    return session.get(RunInput, row.input_item_id).item if row.input_item_id else None
