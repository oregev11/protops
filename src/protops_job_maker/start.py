"""`start_job`: the runner's half of starting one `queued` shard.

The server hands over the shard's raw items (`RunnerPort.start_inputs`) and records the outcome
(`started` / `start_failed`); everything in between needs the model and runs here, on the machine with
the GPU: start the pinned model and read its `/metadata` (`Compute.start`), check the pin, **bleach the
shard's items with that model's own recipe** (+ the run's overrides, `protops_prep.bleach_items`), and
`POST /run` (`Compute.send`). A shard left with nothing to send succeeds at once with 0 produced. A
problem every shard would hit (an override the recipe rejects, an endpoint serving another model) fails
the whole run; any other failure fails the shard, and so the run.

Imports no database code (K8): the first half of `submit` lives in `job_maker.py`.
"""

import logging
import uuid
from collections.abc import Callable

from protops_compute import Compute
from protops_core import SequenceBatch, SequenceRecord
from protops_job_maker.modelspec import FINGERPRINT, SubmitError, default_compute, effective_recipe, fingerprint
from protops_prep import bleach_items
from protops_wire import RunnerPort
from protops_wire.dto import RunInfo, StartedReq, StartFailedReq, StartInputs

log = logging.getLogger(__name__)


def start_job(
    port: RunnerPort,
    shard_id: uuid.UUID,
    runner_id: uuid.UUID,
    compute_factory: Callable[[str | None], Compute] = default_compute,
) -> str | None:
    """Start a `queued` shard; return the endpoint its model serves at, or None when bleaching left it
    nothing to send (the shard has then succeeded with 0 produced).

    Starts the pinned model and reads its `/metadata`; a `--model-endpoint` must still answer with the
    pinned fingerprint. Bleaches the shard's items with that model's recipe and the run's `--prep`
    overrides, then `POST /run`s them, and tells the server where the model is and what bleaching did.
    A mismatch or a rejected override fails the whole run; any other failure fails the shard (and so the
    run), with an `error_summary`, and re-raises. The runner's entry point.

    Example:
        >>> start_job(port, shard.id, runner.id)
        'http://localhost:8101'
    """
    inputs = port.start_inputs(shard_id)   # a `Conflict` unless the shard is `queued`
    run = inputs.run
    try:
        if run.model_image is None and run.model_endpoint is None:
            raise SubmitError(f"{run.hid} names no model to start (no model_image, no model_endpoint)")
        compute = compute_factory(None if run.model_image else run.model_endpoint)
        started = compute.start(run.model_image or run.model_endpoint, run.task)
    except Exception as exc:  # nothing is up: the rows only go `failed`
        port.start_failed(shard_id, StartFailedReq(runner_id=runner_id, summary=f"submit failed: {exc}", run_wide=False))
        raise
    endpoint, metadata = started.endpoint, started.metadata
    warn_if_gpu_unused(run, metadata)
    try:
        check_pin(run, metadata)
        recipe = effective_recipe(metadata, run.prep_overrides)
    except SubmitError as exc:  # every shard would hit it: the run fails, not just this shard
        compute.teardown(endpoint)
        port.start_failed(shard_id, StartFailedReq(runner_id=runner_id, summary=str(exc), run_wide=True))
        raise
    prep = None
    try:
        records, labels = _records(inputs)
        bleached, prep = bleach_items(records, labels, recipe) if inputs.had_inputs else ([], None)
        if inputs.had_inputs and not bleached:  # every item skipped: nothing to send, nothing failed
            compute.teardown(endpoint)
            port.started(shard_id, StartedReq(
                runner_id=runner_id, endpoint=endpoint, model_name=metadata.get("name"),
                model_version=metadata.get("version"), recipe=recipe, prep=prep, nothing_to_send=True))
            return None
        compute.send(endpoint, run.task, SequenceBatch(items=bleached, params=run.params))
    except Exception as exc:  # bleaching or POST /run failed: stop the model (again, if send already did)
        compute.teardown(endpoint)
        port.start_failed(shard_id, StartFailedReq(runner_id=runner_id, summary=f"submit failed: {exc}",
                                                   run_wide=False, prep=prep))
        raise
    port.started(shard_id, StartedReq(
        runner_id=runner_id, endpoint=endpoint, model_name=metadata.get("name"),
        model_version=metadata.get("version"), recipe=recipe, prep=prep, nothing_to_send=False))
    return endpoint


def warn_if_gpu_unused(run: RunInfo, metadata: dict) -> None:
    """A run that asked for a GPU whose model reports it sees none runs on the CPU while the GPU is billed.
    Warn, don't fail: `reproduce` of older runs and a faked `RUNNER_GPUS` must keep working. A model that reports no
    device (no torch in its image) is unknown, so no warning.

    Example:
        >>> warn_if_gpu_unused(run_asking_for_t4, {"device": "cpu"})   # logs: RUN-3 asked for gpu T4 but ...
    """
    if run.gpu and metadata.get("device") == "cpu":
        log.warning("%s asked for gpu %s but the model reports no CUDA device: it runs on the CPU while the GPU is billed "
                    "(is its image built with a CUDA torch, and the NVIDIA runtime on?)", run.hid, run.gpu)


def check_pin(run: RunInfo, metadata: dict) -> None:
    """A `--model-endpoint` run's container must still serve the model pinned at submit:
    the same name, version, recipe, contract and tasks. An image run is pinned by its digest."""
    if run.model_pin is None:
        return
    now = fingerprint(metadata)
    changed = [field for field in FINGERPRINT if now[field] != run.model_pin.get(field)]
    if changed:
        field = changed[0]
        raise SubmitError(f"{run.model_endpoint} no longer serves the model pinned at submit: {field} was "
                          f"{run.model_pin.get(field)!r}, now {now[field]!r}")


def _records(inputs: StartInputs) -> tuple[list[SequenceRecord], list[str]]:
    """The shard's raw items as records (the structure text copied into each item that uses it), and their labels."""
    records = [
        SequenceRecord(item_id=item.item_id, sequence=item.sequence,
                       structure=inputs.structures[item.structure_ref].text if item.structure_ref else None,
                       structure_format=item.structure_format)
        for item in inputs.items
    ]
    return records, [item.label for item in inputs.items]
