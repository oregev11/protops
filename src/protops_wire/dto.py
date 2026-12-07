"""The data that crosses the runner/server line.

Plain pydantic models, no database rows: a runner on a GPU machine imports this file and
nothing that touches Postgres. The same models are the request and response bodies of the HTTP
API and the return values of the in-process adapter, so both are checked against one definition.

Conventions: ids are `UUID`s (the DB's) next to their readable `hid` (`RUN-7`, `SHD-1`);
`result_cursor` is the model's opaque cursor string; statuses are the strings of
`protops_core.statuses`. Responses ignore unknown fields so a newer server can add one
without breaking an older runner (the protocol version covers real breaks).

Example:
    >>> PageAck(status="applied", written=3, shard_status="running", run_status="running", processed_count=3).status
    'applied'
"""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from protops_core import SequenceRecord


class ProtocolInfo(BaseModel):
    """`GET /ping`: which protocol versions the server speaks, and that its DB and storage answer."""

    protocol: int
    min_protocol: int
    server_version: str


# ---- what a runner is told about its run and shards ---------------------------------------


class ShardBrief(BaseModel):
    id: uuid.UUID
    hid: str                       # SHD-3
    shard_index: int
    status: str


class RunInfo(BaseModel):
    """Everything a runner reads off the run row: the GPU check, which model to start and how
    to check its pin, the task, and the bleaching overrides and recipe."""

    id: uuid.UUID
    hid: str                       # RUN-7
    status: str
    task: str
    params: dict
    gpu: str | None                # canonical spec: None (CPU), 'any', 'A10G', 'A100:4'
    n_shards: int
    model_image: str | None        # pinned digest of an image run
    model_endpoint: str | None     # a --model-endpoint run
    model_name: str | None
    model_version: str | None
    model_pin: dict | None         # fingerprint pinned at submit (endpoint runs)
    prep: dict | None              # `runs.prep` as stored: {'overrides', 'recipe', and for old runs 'notes', …}
    produced_count: int            # the run's roll-up, for the "done: N produced" line
    shards: list[ShardBrief]

    @property
    def prep_overrides(self) -> dict[str, dict]:
        return (self.prep or {}).get("overrides") or {}

    @property
    def prep_recipe(self) -> list[dict] | None:
        return (self.prep or {}).get("recipe")


class ClaimedShard(BaseModel):
    """A shard this runner owns now, with the GPUs it leased for it."""

    id: uuid.UUID
    hid: str
    shard_index: int
    status: str                    # queued: start it; running: taken over, adopt or restart it
    devices: list[str]             # leased GPU indices; [] for a CPU run
    result_cursor: str | None
    processed_count: int
    model_endpoint: str | None
    item_from: int | None          # this shard's slice of the run's items
    item_to: int | None
    prep: dict | None              # `run_shards.prep` ({'notes', 'skipped', 'sent'}), kept across a takeover
    run: RunInfo


class ShardState(BaseModel):
    """A shard and its run as the server sees them now (what the orchestrator re-reads each loop)."""

    shard_id: uuid.UUID
    shard_status: str
    run_status: str
    owner_runner_id: uuid.UUID | None
    result_cursor: str | None
    processed_count: int
    produced_count: int
    total_expected: int | None
    model_endpoint: str | None
    prep: dict | None              # `run_shards.prep`: what bleaching did to this shard's items
    run_produced_count: int        # the run's roll-up (all shards)


# ---- setup and liveness -------------------------------------------------------------------


class PrepareReq(BaseModel):
    """First call of a runner: this machine, its GPUs, and which shard (if `--shard`)."""

    shard_index: int | None
    host_name: str
    devices: list[str]
    gpu_type: str | None
    launcher: str
    launch_ref: str | None
    instance_type: str | None = None   # a rented machine's price traits; a laptop sends none
    spot: bool = False
    usd_per_hour: float | None = None


class PrepareReply(BaseModel):
    host_id: uuid.UUID
    run: RunInfo


class GpuStatus(BaseModel):
    usable: int                    # GPUs this runner could lease now (free, or a dead runner's of this run)
    holders: str                   # who holds the others, for the "waiting for GPUs" message


class RegisterReq(BaseModel):
    """The runner makes up its own `runner_id`, so a retried registration is the same runner."""

    runner_id: uuid.UUID
    host_id: uuid.UUID
    parent_id: uuid.UUID | None
    started_by: str
    git_sha: str | None
    launcher: str
    launch_ref: str | None
    image: str | None = None       # the runner image as its launcher named it; optional: older runners omit it


class RunnerInfo(BaseModel):
    runner_id: uuid.UUID
    hid: str                       # RNR-5
    host_id: uuid.UUID


class Beat(BaseModel):
    """The answer to a heartbeat."""

    status: str                    # running | draining
    lost: bool                     # this runner's own heartbeat had gone stale: it must stop writing
    token: str | None = None       # a fresh run token when the current one is half used up


# ---- claiming, holding, closing -----------------------------------------------------------


class ClaimReply(BaseModel):
    kind: Literal["claimed", "busy", "nothing"]
    claim: ClaimedShard | None = None


CloseMode = Literal["finished", "handed_back", "lost"]


class CloseReply(BaseModel):
    owned: bool                    # False: the shard was no longer this runner's (another runner took it over)


class HoldReply(BaseModel):
    until: datetime
    run_hid: str
    shard_index: int


# ---- starting a shard (bleaching stays on the runner) -------------------------------------


class RawItem(BaseModel):
    """One item of a shard before bleaching: the model's `item_id`, the sequence, and which structure
    (a key into `StartInputs.structures`). `label` names it in bleaching notes (`SEQ-9 + STR-3`)."""

    item_id: str
    label: str
    sequence: str | None = None
    structure_ref: str | None = None
    structure_format: str | None = None


class StructureText(BaseModel):
    text: str
    format: str


class StartInputs(BaseModel):
    """What the runner needs to bleach and send a shard: its raw items, each distinct structure
    once, and whether the run had inputs at all (a run without inputs sends params only)."""

    run: RunInfo
    items: list[RawItem]
    structures: dict[str, StructureText]
    had_inputs: bool


class StartedReq(BaseModel):
    """The model is up and has the batch: record where, and what bleaching did."""

    runner_id: uuid.UUID
    endpoint: str
    model_name: str | None
    model_version: str | None
    recipe: list[dict]
    prep: dict | None              # {'notes', 'skipped', 'sent'}
    nothing_to_send: bool          # every item skipped: the shard succeeds with 0 produced


class StartFailedReq(BaseModel):
    runner_id: uuid.UUID
    summary: str
    run_wide: bool                 # a pin mismatch or rejected override: every shard would hit it
    prep: dict | None = None       # bleaching notes recorded before the failure


# ---- driving a shard ----------------------------------------------------------------------


class PageReq(BaseModel):
    """One `GET /results` page of the model, to be written exactly once."""

    runner_id: uuid.UUID
    from_cursor: str               # the cursor this page was fetched with: the compare-and-set key
    items: list[SequenceRecord]
    next_cursor: str
    done: bool
    produced_count: int
    total_expected: int | None
    log_uri: str | None            # where the runner just put the run log (the report links to it)


class PageAck(BaseModel):
    status: Literal["applied", "duplicate", "lost"]
    written: int = 0
    problems: list[str] = []
    shard_status: str
    run_status: str
    processed_count: int
    run_produced_count: int = 0


FinishMode = Literal["succeeded", "failed", "cancelled", "released", "crashed"]


class FinishReq(BaseModel):
    runner_id: uuid.UUID
    mode: FinishMode
    message: str
    log_uri: str | None = None


# ---- small request / reply bodies of the HTTP routes ---------------------------------------


class GpuStatusReq(BaseModel):
    host_id: uuid.UUID


class HeartbeatReq(BaseModel):
    active_shards: int | None
    shards_finished: int | None
    check_lost: bool


class StoppedReq(BaseModel):
    exit_reason: str
    last_error: str | None
    shards_finished: int
    final_beat: bool


class ShardErrorReq(BaseModel):
    shard_id: uuid.UUID
    message: str


class DrainReply(BaseModel):
    drained: int


class CountReply(BaseModel):
    count: int


class ClaimReq(BaseModel):
    shard_index: int | None
    gpus_per_shard: int


class CloseReq(BaseModel):
    runner_id: uuid.UUID
    mode: CloseMode
    keep_gpus: bool


class HoldReq(BaseModel):
    shard_id: uuid.UUID
    seconds: float


class HoldStatus(BaseModel):
    holding: bool


class RunnerIdReq(BaseModel):
    runner_id: uuid.UUID


class ModelLogReq(BaseModel):
    uri: str


class ReportReq(BaseModel):
    log_uri: str | None


class TokenReply(BaseModel):
    """`POST /api/v1/runs/{run}/runner-token`: a run token for that run."""

    token: str
    run_id: uuid.UUID
    run_hid: str
    expires_in_s: float


class StartRunReq(BaseModel):
    """`POST /api/v1/runs/{run}/start`: the flags the runner should get (`--run RUN-n --n-parallel 2 …`)."""

    runner_args: list[str]
    started_by: str | None = None


class StartRunReply(BaseModel):
    launch_ref: str     # how the launcher finds the runner again (a container name, or `user@host:container`)
    launcher: str
    start_timeout_s: float | None = None   # how long the CLI should wait for it to register (a cloud VM takes minutes)


class LaunchRunner(BaseModel):
    hid: str
    status: str


class LaunchStatus(BaseModel):
    """What came of a launch so far: is the runner's container alive, which runner rows registered with this launch
    ref (the first is the parent of `--n-parallel`), and its last output while none has."""

    alive: bool
    runners: list[LaunchRunner]
    logs: list[str]


class TextReply(BaseModel):
    """A finished piece of text for the CLI to print (`run list`, `runners list`)."""

    text: str


class StructureRow(BaseModel):
    """One structure file of a run: its handle, format, and the run and sequence it belongs to (handles; null when none)."""

    hid: str
    format: str
    run: str | None = None
    sequence: str | None = None


class StructuresReply(BaseModel):
    """`GET /api/v1/structures`: the structures asked for by run and/or id, and the ids that matched nothing."""

    structures: list[StructureRow]
    missing: list[str] = []


class ModelsReply(BaseModel):
    """The model images the hub's runners can get (`protops models list`): each model's short name and its tags, `latest` first."""

    models: list[tuple[str, list[str]]]


class SubmitReq(BaseModel):
    """`POST /api/v1/runs`: a run, as the CLI resolved it on its own machine.

    The CLI reads the input files (`files`: path -> text) and pins the model (`pinned_image`, or `endpoint_metadata`
    for a `--model-endpoint`): the machine that has the image and the files is the one that can. The API resolves the
    inputs into the catalog and writes the run, whole."""

    task: str
    params: dict = {}
    model: str | None = None
    pinned_image: str | None = None
    build_record: dict | None = None   # what the image's labels say about how it was built
    model_endpoint: str | None = None
    endpoint_metadata: dict | None = None
    sequences: str | None = None
    structures: str | None = None
    files: dict[str, str] = {}
    prep: dict[str, dict] = {}
    gpu: str | None = None
    shards: int = 1
    request: dict = {}
    submitted_by: str | None = None
    code_version: str | None = None   # the commit of the CLI's checkout; the API's own is the fallback


class PrepReq(BaseModel):
    """`POST /api/v1/runs/prep`: what bleaching would do to these inputs for this model, nothing kept (`protops run prep`).

    As in `SubmitReq`, the CLI reads what only its machine has: the input files (`files`: path -> text) and the model's
    `/metadata` (an image's recipe is read by running it once, an endpoint's by asking it)."""

    model: str | None = None
    model_endpoint: str | None = None
    metadata: dict
    sequences: str | None = None
    structures: str | None = None
    files: dict[str, str] = {}
    prep: dict[str, dict] = {}


class SubmitReply(BaseModel):
    run_id: uuid.UUID
    hid: str
    n_shards: int
    gpu: str | None
    warnings: list[str] = []   # the run was written; these are things to look at (the model image is not in the registry yet)


class BuildReply(BaseModel):
    """`GET /api/v1/runs/{run}/build`: what `protops run reproduce` needs: the pinned model, how it was built, and the
    runner images the run's runners started from."""

    run_hid: str
    model_name: str
    model_version: str
    model_image: str | None
    model_endpoint: str | None
    build_record: dict | None
    runner_images: list[str] = []
    present: bool | None = None   # whether the registry still has model_image; None = the API couldn't ask


class ReproduceReq(BaseModel):
    """`POST /api/v1/runs/{run}/reproduce`: `model_image` + `build_record` replace the pin when the CLI rebuilt it."""

    model_image: str | None = None
    build_record: dict | None = None
    submitted_by: str | None = None
    code_version: str | None = None   # as in SubmitReq


class ShellTargetReply(BaseModel):
    """`GET /api/v1/runs/{run}/shell-target`: the container `run shell` opens, and how to reach its host."""

    shard: str
    host: str
    launcher: str
    container: str
    where: str | None = None   # `user@host` (ssh) or `job/rank` (skypilot): what the launcher needs to find the machine


class StatusReply(BaseModel):
    """`GET /api/v1/runs/{run}/status`: the `run status` text, plus what `run wait` needs to decide."""

    text: str
    hid: str
    status: str
    terminal: bool
    produced_count: int
    error_summary: str | None


class ResultReply(BaseModel):
    """`GET /api/v1/runs/{run}/result?format=…`: the data (stdout) and the notes (stderr) of `run result`."""

    body: str
    notes: list[str]


class LogEntry(BaseModel):
    time: datetime
    text: str


class LogsReply(BaseModel):
    """`GET /api/v1/runs/{run}/logs`: each log source of the run with the time of every line (the CLI merges and
    prints them), and whether the run had ended before they were read (so `-f` can stop)."""

    ended: bool
    sources: dict[str, list[LogEntry]]

