"""`POST /api/v1/runs`: the API writes a run the CLI resolved. Real Postgres, pins arrive in the body."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from protops_catalog.api import get_session, get_storage_backend
from protops_compute.image_registry import ImageInfo, Unchecked
from protops_config.config import ApiAuthConfig
from protops_config.version import code_version
from protops_db.models import Run, SequenceRow
from protops_service.routers.runner import install_error_handlers
from protops_service.routers.runs import get_image_registry, router, runners_router
from protops_service.tokens import get_auth_config, mint
from protops_storage.local import LocalStorage

pytestmark = pytest.mark.integration

META = {"name": "mock-score", "version": "0.1.0", "tasks": ["score"], "contract_version": 2, "prep": []}
FASTA = ">a\nMKTAYIAK\n>b\nGGGSSS\n"


ECR = "123456789012.dkr.ecr.us-east-2.amazonaws.com"


class FakeRegistry:
    """Answers for the images in `have` (reference -> ImageInfo); `unchecked` makes it unable to tell."""

    def __init__(self, have=(), unchecked=False):
        self.have, self.unchecked = dict.fromkeys(have, ImageInfo("x@sha256:" + "a" * 64)), unchecked

    def lookup(self, ref):
        if self.unchecked:
            raise Unchecked("no docker")
        return self.have.get(ref)

    def models(self):
        if self.unchecked:
            raise Unchecked("no docker")
        return [("mock", ["latest", "abc"])]


@pytest.fixture
def registry():
    return FakeRegistry()


@pytest.fixture
def api(db_session, tmp_path, registry):
    app = FastAPI()
    app.include_router(router)
    app.include_router(runners_router)
    install_error_handlers(app)
    app.dependency_overrides[get_session] = lambda: db_session
    app.dependency_overrides[get_storage_backend] = lambda: LocalStorage(tmp_path)
    app.dependency_overrides[get_image_registry] = lambda: (registry, ECR)
    app.dependency_overrides[get_auth_config] = lambda: ApiAuthConfig(secrets=("submit",))
    return TestClient(app)


def test_an_image_run_is_written_with_the_pin_the_cli_sent_and_the_file_it_read(api, db_session):
    body = dict(task="score", model="protops-model-mock:1", pinned_image="protops-model-mock@sha256:abc",
                sequences="in.fasta", files={"in.fasta": FASTA}, shards=2, gpu="A10G", request={"model": "x"},
                submitted_by="alice")
    reply = api.post("/api/v1/runs", json=body)
    assert reply.status_code == 201
    run = db_session.get(Run, reply.json()["run_id"])
    assert (reply.json()["hid"], reply.json()["n_shards"], reply.json()["gpu"]) == (run.hid, 2, "A10G")
    assert (run.model_image, run.submitted_by, run.status, run.request) == ("protops-model-mock@sha256:abc", "alice", "queued", {"model": "x"})
    assert db_session.query(SequenceRow).filter(SequenceRow.source != "inline").count() >= 2


def test_the_build_record_the_cli_read_from_the_image_is_stored_on_the_run(api, db_session):
    record = {"git_sha": "37c0f909d73e3f1c", "dirty": False}
    body = dict(task="score", model="m:1", pinned_image="m@sha256:abc", build_record=record, sequences="seq:MKTAYIAK")
    reply = api.post("/api/v1/runs", json=body)
    assert reply.status_code == 201
    assert db_session.get(Run, reply.json()["run_id"]).build_record == record


def test_an_endpoint_run_uses_the_metadata_the_cli_fetched(api, db_session):
    reply = api.post("/api/v1/runs", json=dict(task="score", model_endpoint="http://localhost:8101", endpoint_metadata=META,
                                              sequences="seq:MKTAYIAK"))
    run = db_session.get(Run, reply.json()["run_id"])
    assert (run.model_name, run.model_version, run.model_endpoint) == ("mock-score", "0.1.0", "http://localhost:8101")
    assert run.model_pin["name"] == "mock-score"


@pytest.mark.parametrize("body, match", [
    (dict(task="score", model="m:1", pinned_image="m@sha256:a", sequences="in.fasta"), "didn't send this file"),
    (dict(task="nonsense", model="m:1", pinned_image="m@sha256:a", sequences="seq:MKT"), "nonsense"),
    (dict(task="score", sequences="seq:MKT"), "exactly one of"),
    (dict(task="score", model="m:1", pinned_image="m@sha256:a", sequences="seq:MK1"), "residue letters only"),
])
def test_a_bad_request_is_a_422_that_says_why_and_writes_nothing(api, db_session, body, match):
    reply = api.post("/api/v1/runs", json=body)
    assert reply.status_code == 422 and match in reply.json()["detail"]
    assert db_session.query(Run).count() == 0


def test_a_run_token_cannot_submit(api, db_session):
    token = mint(__import__("uuid").uuid4(), ApiAuthConfig(secrets=("submit",)))
    assert api.post("/api/v1/runs", json=dict(task="score"), headers={"Authorization": f"Bearer {token}"}).status_code == 403


def test_the_run_records_the_commit_the_cli_sent_and_falls_back_to_the_apis_own(api, db_session):
    body = dict(task="score", model="m:1", pinned_image="m@sha256:abc", sequences="seq:MKTAYIAK")
    sent = db_session.get(Run, api.post("/api/v1/runs", json={**body, "code_version": "cli-checkout-sha"}).json()["run_id"])
    old_cli = db_session.get(Run, api.post("/api/v1/runs", json=body).json()["run_id"])   # a CLI from before the field
    assert sent.git_sha == "cli-checkout-sha"
    assert old_cli.git_sha == code_version()

    again = api.post(f"/api/v1/runs/{sent.hid}/reproduce", json={"code_version": "other-checkout"}).json()
    assert db_session.get(Run, again["run_id"]).git_sha == "other-checkout"


def test_a_run_can_be_reproduced_through_the_api_and_says_what_it_was_built_from(api, db_session):
    record = {"git_sha": "37c0f909d73e3f1c", "dirty": False}
    body = dict(task="score", model="m:1", pinned_image="reg/m@sha256:abc", build_record=record, sequences="in.fasta",
                files={"in.fasta": FASTA}, shards=2, request={"model": "m:1"}, submitted_by="alice")
    first = api.post("/api/v1/runs", json=body).json()

    build = api.get(f"/api/v1/runs/{first['hid']}/build").json()
    assert (build["model_image"], build["build_record"], build["runner_images"]) == ("reg/m@sha256:abc", record, [])

    reply = api.post(f"/api/v1/runs/{first['hid']}/reproduce", json={"submitted_by": "dana"})
    assert reply.status_code == 201 and reply.json()["hid"] != first["hid"] and reply.json()["n_shards"] == 2
    again = db_session.get(Run, reply.json()["run_id"])
    assert (again.model_image, again.submitted_by, again.request["reproduced_from"]) == ("reg/m@sha256:abc", "dana", first["hid"])
    assert str(again.reproduced_from) == first["run_id"]


def test_reproducing_an_unknown_run_is_a_404_and_a_run_token_cannot_do_it(api):
    assert api.get("/api/v1/runs/RUN-99/build").status_code == 404
    token = mint(__import__("uuid").uuid4(), ApiAuthConfig(secrets=("submit",)))
    assert api.post("/api/v1/runs/RUN-1/reproduce", json={}, headers={"Authorization": f"Bearer {token}"}).status_code == 403


def test_an_unknown_run_is_named_once_with_a_way_to_find_the_right_one(api):
    assert api.get("/api/v1/runs/RUN-99/status").json()["detail"] == "no run RUN-99 (protops run list shows the runs)"
    assert api.get("/api/v1/runs/nonsense/status").json()["detail"] == "no run nonsense (protops run list shows the runs)"


def submit_model(api, model, **extra):
    return api.post("/api/v1/runs", json=dict(task="score", model=model, sequences="seq:MKTAYIAK", **extra))


@pytest.mark.parametrize("typed, stored, pinned", [
    ("mock-model", f"{ECR}/protops-model-mock-model:latest", False),
    ("mock_model:8190f80b3c1d", f"{ECR}/protops-model-mock-model:8190f80b3c1d", False),
    ("mock-model@sha256:" + "b" * 64, f"{ECR}/protops-model-mock-model@sha256:" + "b" * 64, True),
    (f"{ECR}/protops-model-x@sha256:" + "c" * 64, f"{ECR}/protops-model-x@sha256:" + "c" * 64, True),
    ("ghcr.io/x/protops-model-y:1", "ghcr.io/x/protops-model-y:1", False),
])
def test_a_short_model_name_is_stored_expanded_and_pinned_only_when_a_digest_was_given(api, db_session, typed, stored, pinned):
    reply = submit_model(api, typed, request={"model": typed})
    assert reply.status_code == 201
    run = db_session.get(Run, reply.json()["run_id"])
    assert (run.model_image, run.model_image_pinned, run.request) == (stored, pinned, {"model": typed})


def test_a_model_missing_from_the_registry_is_a_warning_not_an_error(api, db_session):
    reply = submit_model(api, "mock-model")
    assert reply.status_code == 201
    assert "is not in the registry yet: protops images push mock-model" in reply.json()["warnings"][0]
    assert db_session.get(Run, reply.json()["run_id"]).status == "queued"


def test_without_a_registry_a_missing_model_is_told_to_build_it_not_to_push_it(api, registry):
    api.app.dependency_overrides[get_image_registry] = lambda: (registry, None)
    warning = submit_model(api, "nosuch").json()["warnings"][0]
    assert "is not on the machine that runs it yet: protops build nosuch" in warning and "registry" not in warning


def test_a_model_in_the_registry_gives_no_warning(api, registry):
    registry.have = {f"{ECR}/protops-model-mock-model:latest": ImageInfo("x")}
    assert submit_model(api, "mock-model").json()["warnings"] == []


def test_a_registry_that_cannot_be_asked_is_a_warning_too(api, registry):
    registry.unchecked = True
    assert "couldn't check" in submit_model(api, "mock-model").json()["warnings"][0]


def test_reproduce_copies_the_pin_and_the_build_reports_whether_the_image_is_still_there(api, db_session, registry):
    typed = submit_model(api, "mock-model").json()["run_id"]
    run = db_session.get(Run, typed)
    run.model_image, run.model_image_pinned = f"{ECR}/protops-model-mock-model@sha256:" + "d" * 64, True
    db_session.commit()
    assert api.get(f"/api/v1/runs/{run.hid}/build").json()["present"] is False
    registry.have = {run.model_image: ImageInfo(run.model_image)}
    assert api.get(f"/api/v1/runs/{run.hid}/build").json()["present"] is True
    copy = api.post(f"/api/v1/runs/{run.hid}/reproduce", json={}).json()["run_id"]
    assert (db_session.get(Run, copy).model_image, db_session.get(Run, copy).model_image_pinned) == (run.model_image, True)


def test_the_models_the_hub_can_get_are_listed_from_its_registry(api):
    assert api.get("/api/v1/models").json() == {"models": [["mock", ["latest", "abc"]]]}


def test_a_registry_that_cant_be_asked_is_a_502_with_the_reason(api, registry):
    registry.unchecked = True
    reply = api.get("/api/v1/models")
    assert reply.status_code == 502 and "no docker" in reply.json()["detail"]
