"""Run a finished run again.

Two halves, because two machines are involved. The **API** copies the run's rows (`copy_run`): the same inputs, shards,
parameters and pinned model, as a new queued run that points back at the original. The **CLI's machine** has Docker and
the git checkout, so it checks whether the model image still exists (`pin_image`) and, when it does not, rebuilds it from
the commit its labels recorded (`rebuild_image`), in a throwaway `git worktree` so the checkout is never touched.
"""

import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from protops_compute.image_registry import ImageRegistry, Unchecked
from protops_config.version import code_version
from protops_db.handles import format_handle
from protops_db.models import Run, Runner, RunShard
from protops_db.runs import add_run_inputs, create_run, get_run_inputs
from protops_db.workloads import create_shard
from protops_job_maker.job_maker import DIRTY_LABEL, REVISION_LABEL, SubmitError
from protops_wire.dto import BuildReply

REPO = Path(__file__).resolve().parents[2]


def build_info(session: Session, run: Run, registry: ImageRegistry | None = None) -> BuildReply:
    """What `reproduce` needs to know about `run`: its pinned model, how that image was built, the runner images
    its runners started from (distinct, oldest first), and, when a `registry` can be asked, whether the model image is
    still there (a submitter has no Docker to ask)."""
    present = None
    if registry is not None and run.model_image:
        try:
            present = registry.lookup(run.model_image) is not None
        except Unchecked:
            pass
    images = session.scalars(select(Runner.image).where(Runner.run_id == run.id, Runner.image.is_not(None))
                             .order_by(Runner.handle)).all()
    return BuildReply(run_hid=format_handle(run), model_name=run.model_name, model_version=run.model_version,
                      model_image=run.model_image,
                      model_endpoint=None if run.model_image else run.model_endpoint, build_record=run.build_record,
                      runner_images=list(dict.fromkeys(images)), present=present)


def copy_run(session: Session, source: Run, *, model_image: str | None = None, build_record: dict | None = None,
             submitted_by: str | None = None, git_sha: str | None = None) -> Run:
    """A new `queued` run with the inputs, shard ranges, parameters, GPU and pinned model of `source`, and
    `reproduced_from` (and `request["reproduced_from"]`) naming it. `model_image` (with its `build_record`) replaces the pinned image when the
    original had to be rebuilt. Flushed, not committed; starts nothing."""
    if source.model_image is None and source.model_endpoint is None:
        raise SubmitError(f"{format_handle(source)} has no pinned model to run again")
    run = create_run(
        session, model_name=source.model_name, model_version=source.model_version, task=source.task,
        params=dict(source.params or {}), git_sha=git_sha or code_version(),
        prep={"overrides": (source.prep or {}).get("overrides", {}), "recipe": None}, gpu=source.gpu,
        n_shards=source.n_shards, submitted_by=submitted_by or source.submitted_by,
        model_image=model_image or source.model_image,
        model_endpoint=None if (model_image or source.model_image) else source.model_endpoint,   # an image run's endpoint is its finished container's
        model_pin=source.model_pin, reproduced_from=source.id, request={**(source.request or {}), "reproduced_from": format_handle(source)},
        build_record=build_record if model_image else source.build_record,
        model_image_pinned=bool(model_image) or source.model_image_pinned)   # the same image again, exactly
    add_run_inputs(session, run.id, get_run_inputs(session, source.id).values())
    for shard in session.scalars(select(RunShard).where(RunShard.run_id == source.id).order_by(RunShard.shard_index)):
        create_shard(session, run.id, shard_index=shard.shard_index, item_from=shard.item_from, item_to=shard.item_to,
                     count=shard.count, seed=shard.seed)
    return run


def short_name(model_name: str) -> str:
    """`mock-model` for a run whose model is called `mock-model` or, before its first shard read `/metadata`, by its
    image repository, `protops-model-mock-model`.

    Example:
        >>> short_name("protops-model-mock-model"), short_name("mock-model")
        ('mock-model', 'mock-model')
    """
    return model_name.removeprefix("protops-model-")


def model_dir(model_name: str, repo: Path) -> Path:
    """`models/<name>` for a model called `mock-model` (folders use `_`, model names `-`)."""
    folder = repo / "models" / short_name(model_name).replace("-", "_")
    if not (folder / "Dockerfile").is_file():
        raise SubmitError(f"no models/{folder.name}/Dockerfile at this commit: can't rebuild {model_name}")
    return folder


def rebuild_image(model_name: str, git_sha: str, tag: str, *, repo: Path = REPO,
                  run: Callable = subprocess.run, source: str | None = None) -> str:
    """Build `tag` from `models/<model>/Dockerfile` as it was at commit `git_sha`, in a temporary `git worktree` (the
    checkout stays as it is), labelled like any other build. Returns `tag`. `SubmitError` says what to do when the
    commit or the Dockerfile is not there (naming `source`, the repo the image was built from, as where to fetch it), or the build fails."""
    work = Path(tempfile.mkdtemp(prefix="protops-rebuild-"))
    git = ["git", "-C", str(repo)]

    def sh(argv: list[str]) -> subprocess.CompletedProcess:
        result = run(argv, capture_output=True, text=True)
        if result.returncode != 0:
            raise SubmitError(f"{argv[0]} {'worktree' if argv[0] == 'git' else argv[1]} failed: {(result.stderr or result.stdout).strip()[-400:]}")
        return result

    try:
        try:
            sh([*git, "worktree", "add", "--detach", str(work / "src"), git_sha])
        except SubmitError:
            where = f"git fetch {source} (the repo the image was built from)" if source else "git fetch"
            raise SubmitError(f"commit {git_sha[:12]} is not in this checkout: {where}, then try again") from None
        tree = work / "src"
        dockerfile = model_dir(model_name, tree) / "Dockerfile"
        sh(["docker", "build", "-f", str(dockerfile), "-t", tag, "--label", f"{REVISION_LABEL}={git_sha}",
            "--label", f"{DIRTY_LABEL}=false", str(tree)])
        return tag
    finally:
        run([*git, "worktree", "remove", "--force", str(work / "src")], capture_output=True, text=True)
        shutil.rmtree(work, ignore_errors=True)
