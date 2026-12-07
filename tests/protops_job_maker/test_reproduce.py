"""Run a run again: the API copies the rows, the CLI's machine rebuilds a missing image from its commit."""

import subprocess
from types import SimpleNamespace

import pytest

from protops_db.runs import get_run, get_run_inputs
from protops_db.models import Run, RunShard
from protops_job_maker import SubmitError, submit
from protops_job_maker.reproduce import build_info, copy_run, model_dir, rebuild_image

from tests.protops_job_maker.test_submit import ENDPOINT, FakeCompute, add_sequences, storage  # noqa: F401  (fixtures)
from tests.protops_db.test_workloads import _runner

pytestmark = pytest.mark.integration


def source_run(db_session, storage, add_sequences, **kwargs):
    run_id = submit(db_session, storage, task="score", params={"delay_s": 0.2}, gpu="A10G", shards=2,
                    sequence_ids=add_sequences("MKTAYIAK", "GGGGSS", "MVLSPADK"), model="m:1", request={"--sequences": "in.fasta"},
                    image_resolver=lambda image: "reg/protops-model-m@sha256:aa",
                    compute_factory=lambda ep: FakeCompute(db_session), build_record={"git_sha": "37c0f909d73e", "dirty": False}, **kwargs)
    return get_run(db_session, run_id)


def test_a_copy_has_the_same_inputs_shards_parameters_and_pinned_model(db_session, storage, add_sequences):
    source = source_run(db_session, storage, add_sequences)

    copy = copy_run(db_session, source, submitted_by="dana")
    db_session.commit()

    assert copy.id != source.id and copy.status == "queued"
    assert (copy.task, copy.params, copy.gpu, copy.n_shards) == ("score", {"delay_s": 0.2}, "A10G", 2)
    assert (copy.model_name, copy.model_version, copy.model_image) == (source.model_name, source.model_version, "reg/protops-model-m@sha256:aa")
    assert copy.build_record == source.build_record and copy.submitted_by == "dana"
    assert copy.request == {"--sequences": "in.fasta", "reproduced_from": source.hid}
    assert copy.reproduced_from == source.id and source.reproduced_from is None   # the dedicated column
    assert [(s.item_from, s.item_to) for s in sorted(copy.shards, key=lambda s: s.shard_index)] == \
           [(s.item_from, s.item_to) for s in sorted(source.shards, key=lambda s: s.shard_index)]
    # the very same catalog rows, in the same order: nothing is re-read from a path on someone's laptop
    original, again = get_run_inputs(db_session, source.id), get_run_inputs(db_session, copy.id)
    assert [(i.item_id, i.refs) for i in again.values()] == [(i.item_id, i.refs) for i in original.values()]
    assert all(a.id != b.id for a, b in zip(again.values(), original.values()))


def test_a_rebuilt_image_replaces_the_pin_and_its_record(db_session, storage, add_sequences):
    source = source_run(db_session, storage, add_sequences)
    copy = copy_run(db_session, source, model_image="m:repro-37c0f909d73e", build_record={"git_sha": "37c0f909d73e", "dirty": False})
    assert (copy.model_image, source.model_image) == ("m:repro-37c0f909d73e", "reg/protops-model-m@sha256:aa")


def test_an_endpoint_run_keeps_its_endpoint_and_pin(db_session, storage, add_sequences):
    run_id = submit(db_session, storage, task="score", params={}, model_endpoint=ENDPOINT, sequence_ids=add_sequences("MKTAYIAK"),
                    compute_factory=lambda ep: FakeCompute(db_session))
    source = get_run(db_session, run_id)
    copy = copy_run(db_session, source)
    assert (copy.model_endpoint, copy.model_pin, copy.model_image) == (ENDPOINT, source.model_pin, None)


def test_an_image_run_does_not_pass_on_or_show_the_endpoint_of_its_finished_container(db_session, storage, add_sequences):
    source = source_run(db_session, storage, add_sequences)
    source.model_endpoint = "http://protops-model-RUN-4-SHD-2:8000"   # what the runner writes while the shard runs

    assert build_info(db_session, source).model_endpoint is None
    copy = copy_run(db_session, source)
    assert (copy.model_image, copy.model_endpoint) == ("reg/protops-model-m@sha256:aa", None)


def test_a_run_with_no_pinned_model_cannot_be_copied(db_session, storage, add_sequences):
    source = source_run(db_session, storage, add_sequences)
    source.model_image = None
    with pytest.raises(SubmitError, match="no pinned model"):
        copy_run(db_session, source)


def test_build_info_lists_the_runner_images_of_the_run(db_session, storage, add_sequences):
    source = source_run(db_session, storage, add_sequences)
    for image in ("reg/protops:aaa", "reg/protops:aaa", None):
        runner = _runner(db_session, source)
        runner.image = image
    info = build_info(db_session, source)
    assert info.runner_images == ["reg/protops:aaa"] and info.build_record["git_sha"] == "37c0f909d73e"
    assert (info.run_hid, info.model_image) == (source.hid, "reg/protops-model-m@sha256:aa")


# --- rebuild_image: git worktree + docker build, with a fake runner of commands -----------------------------------------


class Recorder:
    def __init__(self, fail_on=None):
        self.argvs, self.fail_on = [], fail_on

    def __call__(self, argv, **_):
        self.argvs.append(argv)
        failed = self.fail_on and self.fail_on in argv
        return SimpleNamespace(returncode=1 if failed else 0, stdout="", stderr="boom" if failed else "")


def repo_with_model(tmp_path, name="mock_model"):
    (tmp_path / "models" / name).mkdir(parents=True)
    (tmp_path / "models" / name / "Dockerfile").write_text("FROM scratch\n")
    return tmp_path


def test_model_dir_maps_a_model_name_to_its_folder(tmp_path):
    assert model_dir("mock-model", repo_with_model(tmp_path)).name == "mock_model"
    assert model_dir("protops-model-mock-model", tmp_path).name == "mock_model"   # a run named by its image, before /metadata
    with pytest.raises(SubmitError, match="no models/other_one/Dockerfile"):
        model_dir("other-one", tmp_path)


def test_a_rebuild_checks_out_the_commit_builds_it_labelled_and_removes_the_worktree(tmp_path, monkeypatch):
    run = Recorder()
    # the worktree is a real directory in the code under test; give it the model folder it would have checked out
    monkeypatch.setattr("protops_job_maker.reproduce.model_dir", lambda name, tree: repo_with_model(tmp_path / "t")  / "models" / "mock_model")
    assert rebuild_image("mock-model", "37c0f909d73e3f1c", "m:repro-37c0", repo=tmp_path, run=run) == "m:repro-37c0"
    kinds = [argv[3] if argv[0] == "git" else argv[1] for argv in run.argvs]
    assert kinds == ["worktree", "build", "worktree"]
    assert run.argvs[0][4:6] == ["add", "--detach"] and run.argvs[0][-1] == "37c0f909d73e3f1c"
    build = run.argvs[1]
    assert "org.opencontainers.image.revision=37c0f909d73e3f1c" in build and "protops.build.dirty=false" in build
    assert run.argvs[2][4:6] == ["remove", "--force"]


def test_a_commit_that_is_not_here_says_how_to_get_it_and_still_cleans_up(tmp_path):
    run = Recorder(fail_on="add")
    with pytest.raises(SubmitError, match="git fetch"):
        rebuild_image("mock-model", "deadbeef", "m:x", repo=tmp_path, run=run)
    assert run.argvs[-1][4:6] == ["remove", "--force"]


def test_a_failing_build_reports_docker_and_still_cleans_up(tmp_path, monkeypatch):
    monkeypatch.setattr("protops_job_maker.reproduce.model_dir", lambda name, tree: repo_with_model(tmp_path / "t") / "models" / "mock_model")
    run = Recorder(fail_on="build")
    with pytest.raises(SubmitError, match="boom"):
        rebuild_image("mock-model", "37c0f909d73e", "m:x", repo=tmp_path, run=run)
    assert run.argvs[-1][4:6] == ["remove", "--force"]


def test_a_commit_that_is_not_here_names_the_repo_the_image_was_built_from(tmp_path):
    """Models live on forks and personal branches, so the message says where to fetch the commit from."""
    with pytest.raises(SubmitError, match="git fetch https://github.com/alice/protops"):
        rebuild_image("mock-model", "deadbeef", "m:x", repo=tmp_path, run=Recorder(fail_on="add"), source="https://github.com/alice/protops")
