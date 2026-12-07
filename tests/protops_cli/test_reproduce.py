"""`protops run reproduce`: what it prints and posts, with a fake API and no Docker."""

import pytest

from protops_cli.reproduce import reproduce
from protops_job_maker.job_maker import SubmitError

INFO = dict(run_hid="RUN-7", model_name="mock-model", model_version="0.2.0", model_image="reg/protops-model-mock-model@sha256:aaa",
            model_endpoint=None, build_record={"git_sha": "37c0f909d73e3f1c", "dirty": False}, runner_images=["reg/protops:abc"])


class FakeRemote:
    def __init__(self, **info):
        self.info, self.posted = {**INFO, **info}, []

    def get(self, path):
        assert path == "/api/v1/runs/RUN-7/build"
        return self.info

    def post_json(self, path, body):
        self.posted.append((path, body))
        return {"hid": "RUN-8"}


def run(remote, rebuild=False, pin=None, rebuild_with=None, record_of=lambda tag: {"git_sha": "37c0f909d73e3f1c", "dirty": False}, code=lambda: None):
    said = []
    new = reproduce(remote, "RUN-7", rebuild=rebuild, say=said.append, user="alice", pin=pin or (lambda ref: ref),
                    rebuild_with=rebuild_with or (lambda *a: None), record_of=record_of, code=code)
    return new, "\n".join(said)


def missing(ref):
    raise SubmitError(f"no image {ref}")


def test_a_present_image_is_run_again_as_recorded():
    remote = FakeRemote()
    new, said = run(remote)
    assert new == "RUN-8" and remote.posted == [("/api/v1/runs/RUN-7/reproduce", {"submitted_by": "alice"})]
    assert "built from    37c0f909d73e" in said and "present" in said
    assert "runner image was reg/protops:abc" in said and "protops runner start --run RUN-8" in said


def test_a_missing_image_says_it_can_be_rebuilt_and_does_nothing_without_the_flag():
    remote = FakeRemote()
    with pytest.raises(ValueError, match="--rebuild"):
        run(remote, pin=missing)
    assert remote.posted == []


def test_a_missing_image_with_no_commit_label_cannot_be_rebuilt():
    with pytest.raises(ValueError, match="no commit label"):
        run(FakeRemote(build_record=None), pin=missing, rebuild=True)


def test_an_image_built_from_uncommitted_changes_cannot_be_rebuilt():
    with pytest.raises(ValueError, match="uncommitted changes"):
        run(FakeRemote(build_record={"git_sha": "37c0f909d73e", "dirty": True}), pin=missing, rebuild=True)


def test_a_rebuild_replaces_the_pin_and_is_honest_when_the_digest_differs():
    remote, built = FakeRemote(), []
    pins = iter([SubmitError("gone"), "reg/protops-model-mock-model@sha256:bbb"])

    def pin(ref):
        item = next(pins)
        if isinstance(item, Exception):
            raise item
        return item

    new, said = run(remote, rebuild=True, pin=pin, rebuild_with=lambda *a: built.append(a))
    assert built == [("mock-model", "37c0f909d73e3f1c", "protops-model-mock-model:repro-37c0f909d73e")]
    assert remote.posted[0][1]["model_image"] == "reg/protops-model-mock-model@sha256:bbb"
    assert remote.posted[0][1]["build_record"]["git_sha"] == "37c0f909d73e3f1c"
    assert "DIFFERENT from the recorded sha256:aaa" in said and new == "RUN-8"
    assert "exists only on this machine" in said


def test_a_run_named_by_its_image_repository_is_rebuilt_under_the_short_name():
    built, pins = [], iter([SubmitError("gone"), "r@sha256:bbb"])

    def pin(ref):
        item = next(pins)
        if isinstance(item, Exception):
            raise item
        return item

    run(FakeRemote(model_name="protops-model-mock-model"), rebuild=True, pin=pin, rebuild_with=lambda *a: built.append(a))
    assert built[0][2] == "protops-model-mock-model:repro-37c0f909d73e"   # not protops-model-protops-model-…


def test_a_rebuild_that_matches_the_recorded_digest_says_identical():
    pins = iter([SubmitError("gone"), "reg/protops-model-mock-model@sha256:aaa"])

    def pin(ref):
        item = next(pins)
        if isinstance(item, Exception):
            raise item
        return item

    _, said = run(FakeRemote(), rebuild=True, pin=pin)
    assert "identical to the recorded image" in said


def test_an_image_run_with_a_stale_endpoint_is_judged_by_its_image():   # also against an API that still sends the endpoint
    remote = FakeRemote(model_image="reg/protops-model-m@sha256:aa", model_endpoint="http://protops-model-RUN-4-SHD-2:8000")
    _, said = run(remote, pin=lambda image: image)
    assert "nothing to rebuild" not in said and "present: re-running against the recorded image" in said


def test_the_new_run_records_the_commit_of_this_checkout_when_there_is_one():
    remote = FakeRemote(model_image="reg/protops-model-m@sha256:aa", model_endpoint=None)
    run(remote, code=lambda: "abc123")
    assert remote.posted[0][1] == {"submitted_by": "alice", "code_version": "abc123"}


def test_an_endpoint_run_has_nothing_to_rebuild():
    remote = FakeRemote(model_image=None, model_endpoint="http://localhost:8001")
    _, said = run(remote, pin=missing)   # pin is never asked about an endpoint
    assert "nothing to rebuild" in said and remote.posted[0][1] == {"submitted_by": "alice"}


def test_the_api_answers_whether_the_image_is_there_so_this_machine_needs_no_docker():
    def no_docker(ref):
        raise AssertionError("the API already said")

    new, said = run(FakeRemote(present=True), pin=no_docker)
    assert new == "RUN-8" and "present" in said
    with pytest.raises(ValueError, match="--rebuild"):   # the API says it is gone: the rebuild path, without asking Docker
        run(FakeRemote(present=False), pin=no_docker)


def test_the_source_repo_is_printed_and_passed_to_the_rebuild():
    """A run records the repo its model image came from; reproduce shows it and rebuilds from it."""
    record = {"git_sha": "37c0f909d73e3f1c", "dirty": False, "source": "https://github.com/alice/protops"}
    seen = {}
    pin = lambda ref: ref if ref.startswith("protops-model-mock-model:repro-") else missing(ref)   # the recorded image is gone; the rebuilt one is there
    _, said = run(FakeRemote(build_record=record), pin=pin, rebuild=True, rebuild_with=lambda *a, **kw: seen.update(kw))
    assert "source repo   https://github.com/alice/protops" in said and "fetched from https://github.com/alice/protops" in said
    assert seen == {"source": "https://github.com/alice/protops"}
