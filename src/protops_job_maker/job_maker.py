"""protops-job-maker: `submit` writes the job, `start_job` (`start.py`) starts one shard of it.

`submit`, in-process, before `protops run submit` returns — it starts nothing:

1. Check the task and the input shape, and that each `--prep` override names a step and settings
   that exist (`protops-prep`'s registry). Parse the GPU and split the items into `--shards N`
   ranges (`shards.py`). User input was already turned into catalog ids by `sources.py`.
2. **Pin the model**: an image (`--model`) to its digest (`pin_image`), so every shard
   starts exactly that image; a `--model-endpoint` to its `/metadata` (`fingerprint`).
3. Write the whole job and commit: the `queued` RUN row (GPU, `n_shards`, `submitted_by`, the
   pinned model, `params`, the `--prep` overrides, the submit arguments as typed, `git_sha`), its
   input items **unbleached** (`run_inputs` + `run_input_parts`) and its shards (`SHD-0..N-1`).

Nothing picks the run up on its own: a user starts a runner for it (`protops runner run --run
RUN-n`). `start_job(shard_id)` starts one shard from the rows alone, wherever that runner runs:
start the pinned model and read its `/metadata` (`Compute.start`), check the pin, **bleach the
shard's items with that model's own recipe** (+ the run's overrides), record what bleaching did
on the shard, and `POST /run` (`Compute.send`). A shard left with nothing to send succeeds at
once with 0 produced. A problem every shard would hit (an override the recipe rejects, an
endpoint serving another model) fails the whole run (`fail_run`); any other failure fails the
shard, and so the run.
"""

import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session

from protops_compute import Compute
from protops_compute.images import pullable, repository
from protops_config.config import protops_user
from protops_config.version import code_version
from protops_core.gpus import parse_gpu
from protops_core.tasks import SHAPE_LABELS, UnknownTaskError, get_task
from protops_db.runs import add_run_inputs, create_run
from protops_db.workloads import create_shard
from protops_prep import validate as validate_recipe
from protops_job_maker import inputs
from protops_job_maker.modelspec import SubmitError, default_compute, effective_recipe, fingerprint
from protops_job_maker.shards import ShardError, split_items
from protops_storage import StorageBackend


def pin_image(image: str) -> str:
    """The exact image `image` names, as a reference every shard starts as is:
    - on this machine: its **registry digest** when it was pushed (`ghcr.io/x/esm-if@sha256:…`, any
      machine can pull it), else its local digest or id (only machines that have it can run it);
    - not here, but in a registry (`ghcr.io/x/esm-if:abc`): the registry's digest for that tag.
    `SubmitError` when neither has it.

    Example:
        >>> pin_image("ghcr.io/x/protops-model-esm-if:60a2b96f41c3")
        'ghcr.io/x/protops-model-esm-if@sha256:5b0c…'
    """
    import docker
    from docker.errors import APIError, DockerException, ImageNotFound, NotFound

    try:
        client = docker.from_env()
        found = client.images.get(image)
    except ImageNotFound:
        if not pullable(image):
            raise SubmitError(f"no image {image} on this machine: build or pull it first (it's pinned at submit, "
                              "so every shard runs exactly this one)") from None
        try:
            return f"{repository(image)}@{client.images.get_registry_data(image).id}"
        except (NotFound, APIError) as exc:
            raise SubmitError(f"no image {image} here or in its registry ({_first_line(exc)}): "
                              f"protops images push {repository(image).rsplit('/', 1)[-1]}") from None
    except DockerException as exc:
        raise SubmitError(f"can't reach Docker to pin {image}: {exc}") from None
    digests = found.attrs.get("RepoDigests") or []
    return next((d for d in digests if pullable(d)), None) or (digests[0] if digests else found.id)


REVISION_LABEL = "org.opencontainers.image.revision"   # written by scripts/build_model.sh and the Dockerfile
DIRTY_LABEL = "protops.build.dirty"
SOURCE_LABEL = "org.opencontainers.image.source"   # the repo URL the image was built from


def image_build_record(image: str) -> dict | None:
    """What an image says about how it was built, from its OCI labels: `{"git_sha": …, "dirty": …, "source": repo URL}`, or None when the
    image is not on this machine or carries no commit label (built in older versions). It is the data `protops run
    reproduce` needs to rebuild the image from its commit; reading a registry-only image's labels needs its config blob,
    which is not fetched here, so such an image records nothing.

    Example:
        >>> image_build_record("protops-model-mock-model:latest")
        {'git_sha': '37c0f909d73e3f1c…', 'dirty': False}
    """
    import docker
    from docker.errors import DockerException

    try:
        labels = docker.from_env().images.get(image).labels or {}
    except DockerException:
        return None
    if not labels.get(REVISION_LABEL):
        return None
    return {"git_sha": labels[REVISION_LABEL], "dirty": labels.get(DIRTY_LABEL) == "true",
            **({"source": labels[SOURCE_LABEL]} if labels.get(SOURCE_LABEL) else {})}


def _first_line(exc: Exception) -> str:
    return (str(exc).strip().splitlines() or [type(exc).__name__])[0]


def read_image_metadata(image: str) -> dict:
    """What `image` answers on `/metadata`, without loading its model: runs it once with
    `PROTOPS_METADATA_ONLY=1` (the harness prints the JSON and exits, ~1 s, no GPU). For
    `protops run prep --model IMAGE`.

    Example:
        >>> read_image_metadata("protops-model-mock-model:latest")["name"]
        'mock-model'
    """
    import json

    import docker

    from docker.errors import ContainerError, DockerException, ImageNotFound

    try:
        client = docker.from_env()
        if pullable(image):   # in a registry: fetch it first if this machine doesn't have it
            try:
                client.images.get(image)
            except ImageNotFound:
                client.images.pull(image)
        out = client.containers.run(image, environment={"PROTOPS_METADATA_ONLY": "1"}, remove=True)
    except ImageNotFound:
        raise SubmitError(f"no image {image} on this machine: build or pull it first") from None
    except ContainerError as exc:
        raise SubmitError(f"{image} failed before printing its metadata: {exc.stderr.decode(errors='replace')[-500:]}") from None
    except DockerException as exc:
        raise SubmitError(f"can't reach Docker to read {image}'s recipe: {exc}") from None
    lines = [line for line in out.decode().splitlines() if line.strip()]
    if not lines:
        raise SubmitError(f"{image} printed no metadata: is it built on the protops harness?")
    return json.loads(lines[-1])


def parse_image_ref(image: str) -> tuple[str, str]:
    """`repo:tag` → `(repo, tag)`; no tag → `latest`. The tag is only a colon *after the last `/`*,
    so a registry port isn't mistaken for one.

    Example:
        >>> parse_image_ref("localhost:5000/protops-model-esm2:v1")
        ('localhost:5000/protops-model-esm2', 'v1')
        >>> parse_image_ref("r.io/protops-model-esm2@sha256:7ff60773ebfcff45")
        ('r.io/protops-model-esm2', 'sha256:7ff60773ebfc')
    """
    if "@" in image:   # repo@sha256:<64>: the version is the digest, shortened
        repo, _, digest = image.partition("@")
        return repo, digest[:19]
    repo, _, tag = image.rpartition(":")
    if not repo or "/" in tag:
        return image, "latest"
    return repo, tag


def submit(
    session: Session,
    storage: StorageBackend,
    *,
    task: str,
    params: dict,
    model: str | None = None,
    model_endpoint: str | None = None,
    sequence_ids: list[uuid.UUID] = (),
    structure_ids: list[uuid.UUID] = (),
    prep_overrides: dict[str, dict] | None = None,
    gpu: str | None = None,
    shards: int = 1,
    request: dict | None = None,
    compute_factory: Callable[[str | None], Compute] = default_compute,
    image_resolver: Callable[[str], str] | None = None,
    submitted_by: str | None = None,
    build_record: dict | None = None,
    git_sha: str | None = None,
    model_image_pinned: bool = True,
) -> uuid.UUID:
    """Validate a run and write it, whole, as a `queued` RUN with its input items and `shards`
    shards; start nothing. Returns the run id.

    Give exactly one of `model` (an image) / `model_endpoint` (a running container). Inputs are
    catalog ids only — resolve user input with `sources.resolve_sequences/resolve_structures`
    first. Their counts must form a valid shape (`inputs.py`). Nothing is bleached here: each shard
    bleaches its items when it starts, with its model's own recipe;
    `prep_overrides` (`{step: {setting: value}}`, `--prep`) are checked against the step registry
    and stored. The model is pinned: an image to its digest (`image_resolver`, default `pin_image`),
    an endpoint to its `/metadata` (`fingerprint`). `image_resolver` defaults to `pin_image`.
    `gpu` is what the run needs (`A10G`, `A100:4`, `any`; None = CPU; the model contract has no
    GPU hint yet). `shards` splits the items into that many even ranges, fixed now.
    `model_image_pinned` says whether the resolved `model` is already the final pinned reference (the default: `pin_image`
    made it); the API passes False for a short name or tag, which it pins when the run starts.
    `build_record` is what the model image's labels say about its build (`image_build_record`; the CLI reads it where the image is). `submitted_by` is who asked (the CLI sends it to the API), else `PROTOPS_USER` or the OS user. `request` is the submit arguments as typed.
    Raises `SubmitError`/`InputError`/`GpuSpecError` before any row is written.

    Example:
        >>> ids = sources.resolve_sequences(session, storage, "in.fasta")
        >>> submit(session, storage, task="score", params={"delay_s": 0.2}, gpu="A10G", shards=4,
        ...        model_endpoint="http://localhost:8001", sequence_ids=ids)
        UUID('5b0c…')
    """
    if (model is None) == (model_endpoint is None):
        raise SubmitError("give exactly one of --model or --model-endpoint")
    _check_task(task, len(sequence_ids), len(structure_ids))
    gpu = parse_gpu(gpu)
    if shards != 1 and not (sequence_ids or structure_ids):
        raise SubmitError("--shards needs input items to split; a run with no inputs is one shard (for now)")
    if shards != 1 and model_endpoint is not None:
        raise SubmitError("--shards needs --model: a --model-endpoint container serves one run, so its shards "
                          "can't each get their own model")
    overrides = prep_overrides or {}
    _check_overrides(overrides)

    model_pin = None
    if model_endpoint is not None:
        metadata = compute_factory(model_endpoint).client_factory(model_endpoint).metadata()
        model_pin = fingerprint(metadata)
        name, version = metadata["name"], metadata["version"]
    else:
        name, version = parse_image_ref(model)  # until the first shard reads its /metadata
        model = (image_resolver or pin_image)(model)
    _, manifest, _ = inputs.build_items(session, storage, list(sequence_ids), list(structure_ids))
    try:
        ranges = split_items(len(manifest), shards) if shards != 1 else [(None, None)]
    except ShardError as exc:
        raise SubmitError(str(exc)) from None

    run = create_run(
        session, model_name=name, model_version=version, task=task, params=params,
        git_sha=git_sha or code_version(), prep={"overrides": overrides, "recipe": None}, gpu=gpu, n_shards=len(ranges),
        submitted_by=submitted_by or protops_user(), model_image=model, model_endpoint=model_endpoint, model_pin=model_pin,
        request=request, build_record=build_record, model_image_pinned=model_image_pinned and model is not None,
    )
    add_run_inputs(session, run.id, manifest)
    for index, (item_from, item_to) in enumerate(ranges):
        create_shard(session, run.id, shard_index=index, item_from=item_from, item_to=item_to)
    session.commit()
    return run.id


def _check_overrides(overrides: dict[str, dict]) -> None:
    """Each `--prep` override names a step, and settings, that exist (`protops-prep`'s registry):
    a typo fails at submit. Whether the model's recipe has that step is only known when a shard
    starts its model."""
    for step, settings in overrides.items():
        try:
            validate_recipe([{"step": step, **settings}])
        except ValueError as exc:
            raise SubmitError(f"--prep {step}: {exc}") from None


def preview(
    session: Session,
    storage: StorageBackend,
    *,
    model: str | None = None,
    model_endpoint: str | None = None,
    sequence_ids: list[uuid.UUID] = (),
    structure_ids: list[uuid.UUID] = (),
    prep_overrides: dict[str, dict] | None = None,
    compute_factory: Callable[[str | None], Compute] = default_compute,
    metadata_reader: Callable[[str], dict] | None = None,
) -> inputs.RunInputs:
    """What a shard would send this model after bleaching, without creating anything (`protops run prep`): the items,
    and `prep` (recipe, notes, skipped).
    Give exactly one of `model` (an image: its recipe is read without loading it,
    `metadata_reader`) or `model_endpoint` (a running container).

    Example:
        >>> preview(session, storage, model="protops-model-esm-if:latest", structure_ids=[str_31]).prep["notes"]
        {'STR-31': ['drop_water: removed 112 HOH']}
    """
    if (model is None) == (model_endpoint is None):
        raise SubmitError("give exactly one of --model or --model-endpoint")
    metadata = ((metadata_reader or read_image_metadata)(model) if model is not None
                else compute_factory(model_endpoint).client_factory(model_endpoint).metadata())
    recipe = effective_recipe(metadata, prep_overrides or {})
    return inputs.build_items(session, storage, list(sequence_ids), list(structure_ids), recipe)


def _check_task(task: str, n_sequences: int, n_structures: int) -> None:
    """The task is registered and accepts this input shape; checked before any
    model call or RUN row."""
    try:
        spec = get_task(task)
    except UnknownTaskError as exc:
        raise SubmitError(str(exc)) from None
    shape = inputs.input_shape(n_sequences, n_structures)
    if shape not in spec.accepts:
        got = "needs inputs (--sequences, --structures)" if shape == "none" else f"doesn't take {SHAPE_LABELS[shape]}"
        raise inputs.InputError(f"task {task!r} {got}; it takes {', '.join(SHAPE_LABELS[s] for s in sorted(spec.accepts))}")
