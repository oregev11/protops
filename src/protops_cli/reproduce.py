"""`protops run reproduce RUN-n [--rebuild]`: the same run again.

Prints what the run was made of, whether each piece still exists, and then either asks the API for a copy of the run
(same inputs, shards and pinned model) or says exactly what is missing. A model image that is gone is rebuilt from the
commit its labels recorded only with `--rebuild`, and the result is compared with the recorded digest, never assumed equal.
"""

from collections.abc import Callable

from protops_config.version import code_version
from protops_job_maker.job_maker import SubmitError, image_build_record, pin_image
from protops_job_maker.reproduce import rebuild_image, short_name


def reproduce(remote, run: str, *, rebuild: bool, say: Callable[[str], None], user: str | None = None,
              pin: Callable[[str], str] = pin_image, rebuild_with: Callable = rebuild_image,
              record_of: Callable = image_build_record, code: Callable = code_version) -> str:
    """Reproduce `run` through `remote` (the API); returns the new run's handle. Raises `ValueError` with what to do
    when the run can't be reproduced as it is.

    Example:
        >>> reproduce(remote, "RUN-7", rebuild=False, say=print)
        RUN-7  mock-model 0.2.0 …
        'RUN-8'
    """
    info = remote.get(f"/api/v1/runs/{run}/build")
    record = info["build_record"] or {}
    say(f"{info['run_hid']}  {info['model_name']} {info['model_version']}")
    built_from = (record["git_sha"][:12] + (" (uncommitted changes)" if record.get("dirty") else "")) if record else "unknown (the image carried no commit label)"
    say(f"  built from    {built_from}")
    if record.get("source"):
        say(f"  source repo   {record['source']}")
    say(f"  runner image  {', '.join(info['runner_images']) or 'not recorded'}")
    body: dict = {"submitted_by": user, **({"code_version": sha} if (sha := code()) else {})}   # this checkout's commit
    if info["model_endpoint"] and not info["model_image"]:   # an image run keeps the endpoint of a container long gone
        say(f"  model         endpoint {info['model_endpoint']} (nothing to rebuild: the endpoint must still answer as before)")
    else:
        say(f"  model image   {info['model_image']}")
        present = info.get("present")   # the API asked the registry; None = it couldn't, so try this machine's Docker
        if present is None:
            try:
                pin(info["model_image"])
                present = True
            except SubmitError:
                present = False
        if present:
            say("                present: re-running against the recorded image")
        else:
            body.update(_rebuilt(info, record, rebuild, say, rebuild_with, record_of, pin))
    new = remote.post_json(f"/api/v1/runs/{run}/reproduce", body)["hid"]
    say(f"{new}: {info['run_hid']} again, queued. Start it with: protops runner start --run {new}"
        + (f"  (that run's runner image was {info['runner_images'][-1]}; the API starts runners from its own, set by its PROTOPS_IMAGE)" if info["runner_images"] else ""))
    return new


def _rebuilt(info: dict, record: dict, rebuild: bool, say, rebuild_with, record_of, pin) -> dict:
    """The model image is gone: rebuild it when allowed and possible, else raise what to do."""
    sha = record.get("git_sha")
    if not sha:
        raise ValueError("the model image is gone and it carried no commit label, so it can't be rebuilt: "
                         "push the image again (protops images push), or run a new submit")
    if record.get("dirty"):
        raise ValueError(f"the model image is gone and was built from uncommitted changes on {sha[:12]}: it can't be rebuilt")
    say(f"                MISSING. It can be rebuilt from commit {sha[:12]} (models/{short_name(info['model_name']).replace('-', '_')})"
        + (f", fetched from {record['source']}." if record.get("source") else "."))
    if not rebuild:
        raise ValueError("re-run with --rebuild to build it again from that commit (a rebuild may not be bit-identical)")
    tag = f"protops-model-{short_name(info['model_name'])}:repro-{sha[:12]}"
    say(f"                rebuilding {tag} in a temporary git worktree …")
    try:
        rebuild_with(info["model_name"], sha, tag, **({"source": record["source"]} if record.get("source") else {}))
    except SubmitError as exc:
        raise ValueError(str(exc)) from None
    pinned = pin(tag)
    recorded_digest = (info["model_image"] or "").rpartition("@")[2]
    same = bool(recorded_digest) and pinned.endswith(recorded_digest)
    say(f"                rebuilt {pinned}")
    say("                NOTE: this image exists only on this machine. A runner here (the local launcher) can use it; a lab box or "
        "the cloud cannot pull it (a plain `images push` would tag it with your current commit, not the rebuilt one).")
    say("                " + ("identical to the recorded image" if same else
        f"DIFFERENT from the recorded {recorded_digest or 'image'}: same commit and Dockerfile, but a rebuild "
        "need not be bit-identical (timestamps, mirrors). The run records the new image."))
    return {"model_image": pinned, "build_record": record_of(tag)}
