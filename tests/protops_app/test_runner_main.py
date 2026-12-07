"""The runner role's composition root: how a runner gets its port and storage."""

import uuid
from types import SimpleNamespace

import pytest

from protops_app.runner_main import connect, main, run_over_api
from protops_runner.runner import RunnerSetupError
from protops_storage.api import ApiStorage
from protops_storage.patient import PatientStorage
from protops_wire.http_port import HttpRunnerPort
from protops_wire.patient import PatientPort

ENV = {"PROTOPS_API_URL": "http://api:8000", "PROTOPS_API_TOKEN": "prt1.a.b"}


def test_a_runner_without_an_api_is_refused_and_says_what_it_needs(monkeypatch):
    monkeypatch.delenv("PROTOPS_API_URL", raising=False)
    monkeypatch.delenv("PROTOPS_API_TOKEN", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg2://u:p@db/protops")   # no longer a way in (K8)
    with pytest.raises(SystemExit, match="PROTOPS_API_URL and PROTOPS_API_TOKEN"):
        main(["--run", "RUN-7"])


def test_with_an_api_url_and_token_a_runner_gets_the_http_port_and_api_storage_sharing_one_token():
    port, storage = connect(ENV)
    assert isinstance(port, PatientPort) and isinstance(port._inner, HttpRunnerPort)
    assert isinstance(storage, PatientStorage) and isinstance(storage._inner, ApiStorage)
    port._inner.client.set_token("prt1.fresh.token")                  # a refreshed token reaches the storage client too
    assert storage._inner._box.value == "prt1.fresh.token"


@pytest.mark.parametrize("missing", ["PROTOPS_API_URL", "PROTOPS_API_TOKEN"])
def test_the_url_and_the_token_are_both_needed(missing):
    with pytest.raises(RunnerSetupError, match="PROTOPS_API_URL and PROTOPS_API_TOKEN"):
        connect({k: v for k, v in ENV.items() if k != missing})


def test_a_runner_serves_only_the_run_its_token_names(monkeypatch):
    import protops_app.runner_main as module

    run = SimpleNamespace(id=uuid.uuid4(), hid="RUN-7")
    seen = {}
    monkeypatch.setattr(module, "connect", lambda env: ("port", "storage"))
    monkeypatch.setattr(module, "check_api", lambda port, env: run)
    monkeypatch.setattr(module, "run_runner", lambda runner: "done")
    monkeypatch.setattr(module, "runner_from_args", lambda args, storage, resolve, port_for: seen.update(
        ids=(resolve("RUN-7"), resolve(str(run.id))), port=port_for(run.id), storage=storage) or "runner")

    assert run_over_api(SimpleNamespace(run="RUN-7"), ENV) == "done"
    assert seen["ids"] == (run.id, run.id) and seen["port"] == "port" and seen["storage"] == "storage"

    monkeypatch.setattr(module, "runner_from_args", lambda args, storage, resolve, port_for: resolve("RUN-9"))
    with pytest.raises(RunnerSetupError, match="token is for RUN-7, not RUN-9"):
        run_over_api(SimpleNamespace(run="RUN-9"), ENV)
