"""`start_runner`: launch a runner for a run, then wait for it to register."""

import pytest

from protops_db.runs import create_run
from protops_db.workloads import register_host, register_runner
from protops_launchers import LauncherError, start_runner
from protops_launchers import base

pytestmark = pytest.mark.integration


class FakeLauncher:
    """Registers a runner row (as the real container would) after `delay` polls; records the env it got."""

    name = "local"

    def __init__(self, session, delay=1, never=False):
        self.session, self.delay, self.never, self.started = session, delay, never, []

    def start(self, run_hid, runner_args, env):
        self.started.append((run_hid, runner_args, env))
        return "protops-runner-x"

    def logs(self, launch_ref):
        return ["boot", "could not connect to server: host.docker.internal:5544"]

    def alive(self, launch_ref):
        return not self.never

    def appear(self):
        host = register_host(self.session, name="alice-laptop", devices=[])
        run = create_run(self.session, model_name="m", model_version="1", task="score", params={})
        register_runner(self.session, host_id=host.id, run_id=run.id, launcher="local", launch_ref="protops-runner-x")


@pytest.fixture
def launched(db_session, monkeypatch):
    fake = FakeLauncher(db_session)
    monkeypatch.setattr(base, "LAUNCHERS", {"local": lambda **options: fake})
    return fake


def factory_of(session):
    class Ctx:
        def __enter__(self):
            return session

        def __exit__(self, *exc):
            return False
    return lambda: Ctx()


API = {"PROTOPS_API_URL": "http://api:8000", "PROTOPS_API_KEY": "k"}
TOKEN_FOR = lambda env, hid: f"prt1.{hid}.sig"   # what the API would answer


def test_it_waits_for_the_runner_to_register_and_passes_only_config(db_session, launched):
    polls = []

    def sleep(seconds):
        polls.append(seconds)
        launched.appear()

    hid, name, ref = start_runner(factory_of(db_session), "RUN-7", ["--run", "RUN-7"], sleep=sleep,
                                  token_for=TOKEN_FOR,
                                  env={**API, "DATABASE_URL": "postgresql://x", "PROTOPS_USER": "alice", "HOME": "/home/alice"})

    assert (hid[:4], name, ref) == ("RNR-", "local", "protops-runner-x") and polls == [1.0]
    [(run_hid, args, env)] = launched.started
    assert (run_hid, args) == ("RUN-7", ["--run", "RUN-7"])
    assert env == {"PROTOPS_API_URL": "http://api:8000", "PROTOPS_API_TOKEN": "prt1.RUN-7.sig", "PROTOPS_USER": "alice"}
    # the address and a token for this run: no HOME, no DATABASE_URL, no API key, nothing unasked (K8)


def test_a_runner_cannot_be_started_without_an_api(db_session, launched):
    with pytest.raises(LauncherError, match="set PROTOPS_API_URL"):
        start_runner(factory_of(db_session), "RUN-7", ["--run", "RUN-7"], env={"DATABASE_URL": "postgresql://x"})
    assert launched.started == []


def test_a_runner_that_never_registers_shows_its_last_lines(db_session, launched):
    clock = iter(range(0, 1000, 30)).__next__
    with pytest.raises(LauncherError, match="didn't register within 60s; its last lines:\n  boot\n  could not connect"):
        start_runner(factory_of(db_session), "RUN-7", ["--run", "RUN-7"], sleep=lambda s: None, clock=clock,
                     token_for=TOKEN_FOR, env={**API, "PROTOPS_USER": "alice"})


def test_an_unknown_launcher_launches_nothing(db_session, launched):
    with pytest.raises(LauncherError, match="unknown launcher 'k8s'"):
        start_runner(factory_of(db_session), "RUN-7", ["--run", "RUN-7"], launcher="k8s", env={})
    assert launched.started == []


def test_a_runner_that_exits_at_startup_is_reported_at_once(db_session, launched):
    launched.never = True   # e.g. "RUN-7 needs A100 GPUs; this machine has A10G"
    slept = []
    with pytest.raises(LauncherError, match="exited before registering; its last lines:\n  boot"):
        start_runner(factory_of(db_session), "RUN-7", ["--run", "RUN-7"], sleep=slept.append, token_for=TOKEN_FOR, env=API)
    assert slept == []   # no 60 s wait


def test_started_against_the_api_the_runner_gets_a_token_and_the_url_and_no_database_or_storage(db_session, launched):
    asked = []

    def token_for(env, run_hid):
        asked.append((env["PROTOPS_API_URL"], run_hid))
        return "prt1.token.sig"

    launched.delay = 0
    launched.appear()
    start_runner(factory_of(db_session), "RUN-7", ["--run", "RUN-7"], sleep=lambda s: None, token_for=token_for,
                 env={"PROTOPS_API_URL": "http://localhost:8000", "DATABASE_URL": "postgresql://secret", "STORAGE_TARGET": "s3",
                      "STORAGE_S3_BUCKET": "b", "AWS_ACCESS_KEY_ID": "AKIA", "PROTOPS_USER": "alice", "RUNNER_GPUS": "0,1",
                      "HOME": "/home/alice"})

    [(run_hid, args, env)] = launched.started
    assert asked == [("http://localhost:8000", "RUN-7")]
    assert env == {"PROTOPS_API_URL": "http://localhost:8000", "PROTOPS_API_TOKEN": "prt1.token.sig",
                   "RUNNER_GPUS": "0,1", "PROTOPS_USER": "alice"}    # nothing about the database, storage or AWS
