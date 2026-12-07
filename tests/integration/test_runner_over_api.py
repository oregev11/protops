"""A runner that holds a run token and nothing else, through an API restart.

No Docker here: the model is scripted. The API is a real server on a port; mid-run it is stopped and started
again on the same port. The run must finish, every result written once.
"""

import threading
import time

import pytest
from sqlalchemy import func, select

from protops_config.config import ApiAuthConfig
from protops_core import ScoreValue, SequenceRecord
from protops_db.models import Score
from protops_orchestrator import Orchestrator
from protops_service.tokens import mint
from protops_storage.api import ApiStorage
from protops_storage.patient import PatientStorage
from protops_wire.client import ApiClient
from protops_wire.dto import PrepareReq, RegisterReq, StartedReq
from protops_wire.http_port import HttpRunnerPort
from protops_wire.patient import PatientPort
from protops_wire.token import TokenBox
from tests.protops_orchestrator.conftest import ENDPOINT, FakeCompute, ScriptedClient, page
from tests.protops_runner.test_runner import queue, world  # noqa: F401  (world is a fixture)
from tests.support.live_api import LiveServer, runner_app

pytestmark = pytest.mark.integration

CONFIG = ApiAuthConfig(secrets=("outage-secret",))


class RestartsTheApi(ScriptedClient):
    """Before it answers the second poll the API goes down; it is back 2 seconds later."""

    def __init__(self, pages, server):
        super().__init__(pages)
        self.server = server

    def results(self, since):
        if len(self.since_calls) == 1:
            self.server.stop()
            threading.Timer(2.0, self.server.restart).start()
        return super().results(since)


def test_a_run_finishes_exactly_once_through_an_api_restart(world):  # noqa: F811
    run_id = queue(world, shards=1)
    server = LiveServer(runner_app(world.factory, world.storage, CONFIG)).start()
    token = TokenBox(mint(run_id, CONFIG))
    port = PatientPort(HttpRunnerPort(ApiClient(server.url, token)), max_wait_s=60)
    storage = PatientStorage(ApiStorage(server.url, token))
    try:
        host = port.prepare(PrepareReq(shard_index=None, host_name=f"{world.tag}-host", devices=[], gpu_type=None,
                                       launcher="test", launch_ref=None)).host_id
        runner = port.register_runner(RegisterReq(runner_id=__import__("uuid").uuid4(), host_id=host, parent_id=None,
                                                  started_by="test", git_sha=None, launcher="test", launch_ref=None))
        shard = port.claim(runner.runner_id, shard_index=None, gpus_per_shard=0).claim
        port.started(shard.id, StartedReq(runner_id=runner.runner_id, endpoint=ENDPOINT, model_name="mock",
                                          model_version="0.1", recipe=[], prep=None, nothing_to_send=False))
        client = RestartsTheApi([
            page([SequenceRecord(item_id="1", scores=[ScoreValue("length", 8.0)])], "1", total=1),
            page([SequenceRecord(item_id="1", scores=[ScoreValue("length", 9.0)])], "2", done=True, total=1)], server)

        started = time.monotonic()
        status = Orchestrator(port, storage, FakeCompute(client), shard.id, ENDPOINT, runner_id=runner.runner_id,
                              sleep=lambda s: None).run()
    finally:
        server.stop()

    assert status == "succeeded" and time.monotonic() - started >= 2.0   # it really waited out the outage
    with world.factory() as session:
        assert session.scalar(select(func.count()).select_from(Score)) == 2   # each page once
        assert world.storage.get(session.get(__import__("protops_db.models", fromlist=["Run"]).Run, run_id).log_uri)
