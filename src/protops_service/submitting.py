"""`POST /api/v1/runs`: write a run the CLI resolved.

The CLI read the input files; this resolves the inputs into the catalog and runs the same `submit` the CLI used to
call itself, so a run made through the API is the run the old path made. The model is whatever the user typed:
a short name or tag is expanded here to the registry's image and pinned to a digest when the run starts; a digest given
(`name@sha256:…`) or a pin the CLI sent (`pinned_image`) is the pin already. A model that is not in the registry is a
warning in the reply, never an error. For an endpoint run the CLI still sends the endpoint's `/metadata`.
"""
import os

from types import SimpleNamespace

from sqlalchemy.orm import Session

from protops_compute.image_registry import ImageRegistry, Unchecked
from protops_compute.images import expand_model_ref
from protops_db.handles import format_handle
from protops_db.runs import get_run
from protops_job_maker import submit
from protops_job_maker.inputs import InputError
from protops_job_maker.sources import resolve_sequences, resolve_structures
from protops_storage import StorageBackend
from protops_wire.dto import SubmitReply, SubmitReq


def model_warning(registry: ImageRegistry, image: str, has_registry: bool = True) -> str | None:
    """Why this model image may not start, or None when it is there. Without a registry (a laptop or lab box) the image
    is looked up on a machine's Docker, and the fix is to build it.

    Example:
        >>> model_warning(registry, "r.io/protops-model-mock-model:latest")
        'r.io/protops-model-mock-model:latest is not in the registry yet: protops images push mock-model, before you start the run'
        >>> model_warning(registry, "protops-model-my-model:latest", has_registry=False)
        'protops-model-my-model:latest is not on the machine that runs it yet: protops build my_model (or `protops images push my-model --to ssh:user@host` for a lab box), before you start the run'
    """
    try:
        if registry.lookup(image) is not None:
            return None
    except Unchecked as exc:
        return f"couldn't check that {image} exists ({exc}); the run will be checked again when it starts"
    name = image.rsplit("/", 1)[-1].split("@")[0].split(":")[0].removeprefix("protops-model-")
    if image.startswith("sha256:"):
        return f"{image} is not in the registry yet (a local image id)"
    if not has_registry:
        return (f"{image} is not on the machine that runs it yet: protops build {name.replace('-', '_')} "
                f"(or `protops images push {name} --to ssh:user@host` for a lab box), before you start the run")
    return f"{image} is not in the registry yet: protops images push {name}, before you start the run"


def file_reader(files: dict[str, str]):
    """`read(path)` for the source resolvers: the text of a file the CLI sent, or `InputError` naming the one it forgot."""
    def read(path: str) -> str:
        if path not in files:
            raise InputError(f"{path}: the CLI didn't send this file")
        return files[path]
    return read


def submit_run(session: Session, storage: StorageBackend, req: SubmitReq, registry: ImageRegistry | None = None,
               registry_host: str | None = None) -> SubmitReply:
    """Raises `SubmitError` / `InputError` / `GpuSpecError` (all `ValueError`) before any row is written.
    `registry` is where the model is looked up for the warning (None = not asked); `registry_host` expands short names."""
    read = file_reader(req.files)
    sequence_ids = resolve_sequences(session, storage, req.sequences, read) if req.sequences else []
    structure_ids = resolve_structures(session, storage, req.structures, read) if req.structures else []
    image = req.pinned_image or (expand_model_ref(req.model, registry_host) if req.model else None)
    pinned = bool(req.pinned_image) or (image is not None and (image.startswith("sha256:") or "@sha256:" in image))
    warning = model_warning(registry, image, has_registry=bool(registry_host)) if registry and image and not req.pinned_image else None
    given_metadata = SimpleNamespace(client_factory=lambda endpoint: SimpleNamespace(metadata=lambda: req.endpoint_metadata))
    run_id = submit(session, storage, task=req.task, params=req.params, model=req.model, model_endpoint=req.model_endpoint,
                    sequence_ids=sequence_ids, structure_ids=structure_ids, prep_overrides=req.prep, gpu=req.gpu,
                    shards=req.shards, request=req.request, submitted_by=req.submitted_by, build_record=req.build_record,
                    git_sha=req.code_version, model_image_pinned=pinned,
                    compute_factory=lambda endpoint: given_metadata, image_resolver=lambda _: image)
    run = get_run(session, run_id)
    return SubmitReply(run_id=run_id, hid=format_handle(run), n_shards=run.n_shards, gpu=run.gpu,
                       warnings=[warning] if warning else [])
