"""`protops` command line.

An in-process client: `run submit` resolves `--sequences`/`--structures`
into catalog ids with `protops_job_maker.sources`, then calls
`submit()` with those ids; the other `run` commands
read/write protops-db, `models` talks to local Docker. Runs are shown and
accepted as `RUN-n` handles (a uuid works too). Same env-var config as every
other role (DATABASE_URL, STORAGE_*).

Each command is a plain function `(args, ctx)`; `Context` holds the
DB session, storage and job maker, built lazily from env — tests pass
their own. Expected failures print one line (usage → exit 2, runtime →
exit 1); set `PROTOPS_DEBUG=1` to get the traceback instead.
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import nullcontext
from urllib.parse import quote
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from types import SimpleNamespace
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from protops_cli import models as model_images
from protops_service.views.results import FORMATS
from protops_service.views.logs import merge, read_sources
from protops_service.views.status import format_status
from protops_core.tasks import task_names
from protops_core.durations import parse_duration
from protops_prep import outcome as prep_outcome
from protops_prep import validate as validate_recipe
from protops_storage.local import LocalStorage
from protops_storage.overlay import OverlayStorage
from protops_db.handles import format_handle, get_by_handle, is_handle
from protops_db.models import TERMINAL_RUN_STATUSES
from protops_db.runs import get_run, list_runs
from protops_service.views.runners import format_runners
from protops_service.views.runs import format_run_list
from protops_config.config import protops_user
from protops_cli.remote import CliApiError, Remote
from protops_db.workloads import (
    cancel_run, db_now, end_holds, list_runners, live_runners, runner_shards, stop_runner,
)
from protops_launchers.base import get_launcher, launcher_names
from protops_runner.runner import add_arguments as add_runner_arguments


class CliError(Exception):
    """Bad usage — printed without a traceback."""


NO_API = ("no API to talk to. Connect this terminal once: `protops login --url http://localhost:8000` "
          "(a lab box asks for its key; the cloud: `protops login --from protops_aws.env`)")


def _default_session():
    if not os.environ.get("DATABASE_URL"):   # a user's terminal has an API, not a database (only dev work has DATABASE_URL)
        raise CliError(NO_API)
    from protops_db.database import make_engine, make_session_factory
    from protops_db.schema_version import SchemaMismatch, check_database

    engine = make_engine()
    try:
        check_database(engine, ours_name="this CLI")
    except SchemaMismatch as exc:
        raise CliError(str(exc)) from None
    return make_session_factory(engine)()


def _default_storage():
    from protops_storage import get_storage

    return get_storage()


def _default_submit(*args, **kwargs):
    from protops_job_maker import submit

    return submit(*args, **kwargs)


def _default_preview(*args, **kwargs):
    from protops_job_maker import preview

    return preview(*args, **kwargs)


def _default_resolve_sequences(*args):
    from protops_job_maker.sources import resolve_sequences

    return resolve_sequences(*args)


def _default_resolve_structures(*args):
    from protops_job_maker.sources import resolve_structures

    return resolve_structures(*args)


def _default_run_handle(session, run_id: uuid.UUID) -> str:
    return format_handle(get_run(session, run_id))


def _default_start_runner(run_hid: str, runner_args: list[str]) -> tuple[str, str, str]:
    """Ask the API to start a runner: it picks the launcher it is set up with (`PROTOPS_LAUNCHER`)."""
    from protops_launchers.api import start_runner_via_api

    if not os.environ.get("PROTOPS_API_URL"):
        raise CliError(NO_API)
    return start_runner_via_api(os.environ, run_hid, runner_args, progress=lambda line: print(line, file=sys.stderr))


def _default_check_hub(url: str, key: str | None):
    from protops_cli.connect import check_hub

    return check_hub(url, key)


def _default_open_url(url: str) -> bool:
    import webbrowser

    return webbrowser.open(url)


def _default_next_steps(session, run_id: uuid.UUID) -> str:
    run = get_run(session, run_id)
    return runner_hint(run, live_runners(session, run_id=run.id))


@dataclass
class Context:
    out: TextIO = field(default_factory=lambda: sys.stdout)
    submit: Callable = _default_submit
    preview: Callable = _default_preview
    resolve_sequences: Callable = _default_resolve_sequences
    resolve_structures: Callable = _default_resolve_structures
    run_handle: Callable = _default_run_handle
    next_steps: Callable = _default_next_steps
    start_runner: Callable = _default_start_runner
    sleep: Callable[[float], None] = time.sleep
    interactive: Callable[[list[str]], int] = lambda argv: subprocess.call(argv)  # a terminal command, attached to ours
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    make_session: Callable = _default_session
    make_storage: Callable = _default_storage
    check_hub: Callable = _default_check_hub
    open_url: Callable[[str], bool] = _default_open_url
    remote: object = None   # the API, when PROTOPS_API_URL is set: the read commands ask it instead of the database
    settings_file: Path | None = None   # the login file `bin/protops` loaded, for `whoami` to name
    _session: object = None
    _storage: object = None

    @property
    def session(self):
        if self._session is None:
            self._session = self.make_session()
        return self._session

    @property
    def storage(self):
        if self._storage is None:
            self._storage = self.make_storage()
        return self._storage

    def print(self, text: str) -> None:
        print(text, file=self.out)


def parse_params(pairs: list[str]) -> dict:
    """`--param key=value`, values parsed as JSON when they are (`n=3`, `x=0.5`, `flag=true`), else strings.
    `key=@path` takes the file's text as the value, as a string (an alignment, a long sequence: too big for a command line).
    Example: `--param msa=@dhaa.a3m`."""
    params = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise CliError(f"--param expects key=value, got {pair!r}")
        if value.startswith("@"):
            try:
                params[key] = Path(value[1:]).read_text()
            except OSError as exc:
                raise CliError(f"--param {key}: cannot read {value[1:]!r}: {exc.strerror}") from exc
            continue
        try:
            params[key] = json.loads(value)
        except json.JSONDecodeError:
            params[key] = value
    return params


def parse_prep(pairs: list[str]) -> dict[str, dict]:
    """`--prep step.setting=value` → `{step: {setting: value}}` (values parsed like `--param`).

    Example:
        >>> parse_prep(["keep_chains.chains=B", 'drop_hetatm.keep=["HEM"]'])
        {'keep_chains': {'chains': 'B'}, 'drop_hetatm': {'keep': ['HEM']}}
    """
    overrides: dict[str, dict] = {}
    for pair in pairs:
        target, sep, value = pair.partition("=")
        step_name, dot, setting = target.partition(".")
        if not (sep and dot and step_name and setting):
            raise CliError(f"--prep expects step.setting=value, got {pair!r}")
        overrides.setdefault(step_name, {}).update(parse_params([f"{setting}={value}"]))
    return overrides


def _run_id(ctx: Context, value: str) -> uuid.UUID:
    """A run given as `RUN-n` (what people type) or a uuid (what scripts pass)."""
    if is_handle(value):
        return get_by_handle(ctx.session, value, expected="RUN").id
    try:
        return uuid.UUID(value)
    except ValueError:
        raise CliError(f"not a run: {value!r} (expected RUN-<n> or a run uuid)") from None


def cmd_run_submit(args, ctx: Context) -> None:
    """`protops run submit`: resolve each input slot's ONE value into catalog ids, then queue the run
    with its GPU and `--shards N` shards. Starts nothing: a user starts a runner for it.

    Prints `RUN-n  <uuid>`, then the shard count, the GPU and the command that runs it
    (`runner_hint`). Content values (`seq:`, `.fasta`, `.pdb`) are imported by
    `sources` and committed together with the RUN row inside `submit()`; if anything
    fails first, nothing is committed.
    """
    params = parse_params(args.param)  # exactly one of --model / --model-endpoint: enforced by build_parser
    prep_overrides = parse_prep(args.prep)  # before resolving inputs: a typo fails before any import
    if ctx.remote:   # the API writes the run; this machine reads the files and pins the model
        run_id, handle, hint = _submit_remote(args, ctx, params, prep_overrides)
    else:
        run_id, handle, hint = _submit_here(args, ctx, params, prep_overrides)
    ctx.print(f"{handle}  {run_id}")
    if not args.start_runner:
        ctx.print(hint())
        return
    parallel = ["--n-parallel", str(args.n_parallel)] if args.n_parallel else []
    hid, launcher, ref = ctx.start_runner(handle, ["--run", handle, *parallel])
    ctx.print(f"{hid} started ({launcher}, {ref}) for {handle}")


def _submit_here(args, ctx: Context, params: dict, prep_overrides: dict) -> tuple[uuid.UUID, str, Callable[[], str]]:
    sequence_ids = ctx.resolve_sequences(ctx.session, ctx.storage, args.sequences) if args.sequences else []
    structure_ids = ctx.resolve_structures(ctx.session, ctx.storage, args.structures) if args.structures else []
    run_id = ctx.submit(
        ctx.session,
        ctx.storage,
        task=args.task,
        params=params,
        model=args.model,
        model_endpoint=args.model_endpoint,
        sequence_ids=sequence_ids,
        structure_ids=structure_ids,
        prep_overrides=prep_overrides,
        gpu=args.gpu,
        shards=args.shards or 1,
        request=submit_request(args),
    )
    return run_id, ctx.run_handle(ctx.session, run_id), lambda: ctx.next_steps(ctx.session, run_id)


def _submit_remote(args, ctx: Context, params: dict, prep_overrides: dict) -> tuple[uuid.UUID, str, Callable[[], str]]:
    """What only this machine can do - read the input files, or the endpoint's /metadata - then `POST /runs`; the API
    resolves the inputs, expands a short model name and writes the run. It pins the image when the run
    starts, so submitting needs no Docker; its warnings (the image is not in the registry yet) print here."""
    from protops_config.version import code_version
    from protops_job_maker.modelspec import default_compute
    files = _input_files(args)
    body = dict(task=args.task, params=params, model=args.model, model_endpoint=args.model_endpoint,
                sequences=args.sequences, structures=args.structures, files=files, prep=prep_overrides, gpu=args.gpu,
                shards=args.shards or 1, request=submit_request(args), submitted_by=protops_user(),
                code_version=code_version())
    if not args.model:
        body["endpoint_metadata"] = default_compute(args.model_endpoint).client_factory(args.model_endpoint).metadata()
    try:
        reply = ctx.remote.post_json("/api/v1/runs", body)
    except ValueError as exc:   # the API refused it: nothing was written
        raise CliError(str(exc)) from None
    for warning in reply.get("warnings", []):
        ctx.print(f"WARNING: {warning}")
    queued = SimpleNamespace(hid=reply["hid"], n_shards=reply["n_shards"], gpu=reply["gpu"])
    return uuid.UUID(reply["run_id"]), reply["hid"], lambda: runner_hint(queued, [])


def _input_files(args) -> dict[str, str]:
    """The text of each input file the `--sequences` / `--structures` values name: only this machine has them (an
    id, a handle or `seq:…` names nothing to read)."""
    from protops_job_maker.sources import file_value, read_file

    return {path: read_file(path) for path in map(file_value, (args.sequences or "", args.structures or "")) if path}


SUBMIT_ARGS = ("model", "model_endpoint", "task", "sequences", "structures", "param", "prep", "gpu", "shards",
               "start_runner", "n_parallel")


WAIT_POLL_S = 2.0  # `run wait` re-reads the run this often
WAIT_QUEUED_HINT_S = 10.0  # ...and says once how to start a runner if the run is still queued after this long
def submit_request(args) -> dict:
    """The submit arguments exactly as typed, for `RUN.request`: what the user asked for, beside
    what it resolved to. Unset flags are left out.

    Example:
        >>> submit_request(build_parser().parse_args(["run", "submit", "--model", "m:1", "--task", "score"]))
        {'model': 'm:1', 'task': 'score'}
    """
    return {name: getattr(args, name) for name in SUBMIT_ARGS if getattr(args, name, None) not in (None, [], False)}


def runner_hint(run, runners: list) -> str:
    """What happens next to a queued run: nothing, until a user starts a runner for it. Shows the command to
    do it, or the runners already serving the run. Submit never starts anything itself.

    The command is `runner start`: the API starts the runner with its launcher (a container here, a process on the lab
    box, VMs in the cloud), with `--n-parallel` when the run has several shards. `runner run` would serve the run in the
    foreground on THIS machine, which is wrong on a laptop that talks to a cloud API.

    Example:
        >>> print(runner_hint(run, []))
        queued: 4 shards · gpu A10G
        start it:  protops runner start --run RUN-7 [--n-parallel 4]
    """
    shards = f"{run.n_shards} shard{'s' if run.n_shards != 1 else ''}"
    lines = [f"queued: {shards} · gpu {run.gpu or 'none (cpu)'}"]
    if runners:
        lines.append(f"runners serving it: {', '.join(r.hid for r in runners)}")
    else:
        parallel = f" [--n-parallel {run.n_shards}]" if run.n_shards > 1 else ""
        lines.append(f"start it:  protops runner start --run {run.hid}{parallel}")
    return "\n".join(lines)


def cmd_prep(args, ctx: Context) -> None:
    """`protops run prep --model IMAGE | --model-endpoint URL`: what bleaching would do to these
    inputs for this model, without running anything; an image's recipe is
    read without loading its model. Inputs are resolved like `run submit`'s, in a transaction
    that's always rolled back, with file imports going to a throwaway storage, so nothing is kept."""
    prep_overrides = parse_prep(args.prep)
    if ctx.remote:   # the API resolves the inputs and keeps nothing; this machine reads the files and the model's recipe
        ctx.print(_prep_remote(args, ctx, prep_overrides))
        return
    with tempfile.TemporaryDirectory(prefix="protops-prep-") as scratch:
        storage = OverlayStorage(LocalStorage(scratch), ctx.storage)  # imports here, reads the catalog
        savepoint = ctx.session.begin_nested()
        try:
            sequence_ids = ctx.resolve_sequences(ctx.session, storage, args.sequences) if args.sequences else []
            structure_ids = ctx.resolve_structures(ctx.session, storage, args.structures) if args.structures else []
            result = ctx.preview(ctx.session, storage, model=args.model, model_endpoint=args.model_endpoint,
                                 sequence_ids=sequence_ids, structure_ids=structure_ids, prep_overrides=prep_overrides)
        finally:
            savepoint.rollback()
    ctx.print(prep_outcome.preview_text(result.prep, len(result.items)))


def _prep_remote(args, ctx: Context, prep_overrides: dict) -> str:
    """`run prep` against the API: read the input files and the model's metadata here, then `POST /runs/prep`."""
    if (args.model is None) == (args.model_endpoint is None):
        raise CliError("give exactly one of --model or --model-endpoint")
    image, metadata = _model_metadata(args)
    body = dict(model=image, model_endpoint=args.model_endpoint, metadata=metadata, sequences=args.sequences,
                structures=args.structures, files=_input_files(args), prep=prep_overrides)
    try:
        return ctx.remote.post_json("/api/v1/runs/prep", body)["text"]
    except ValueError as exc:   # the API refused it: nothing was kept
        raise CliError(str(exc)) from None


def _model_metadata(args) -> tuple[str | None, dict]:
    """The model's `/metadata`, read where only this machine can: an image's recipe means running it once with Docker here
    (a short name is expanded with the hub's registry, and an ECR one logged in to first, as `images push` does); an endpoint
    is asked. Returns the image reference (None for an endpoint) and the metadata."""
    from protops_compute.images import expand_model_ref
    from protops_job_maker.job_maker import read_image_metadata
    from protops_job_maker.modelspec import default_compute
    from protops_launchers.images import ecr_login_for

    try:
        if args.model:
            image = expand_model_ref(args.model, os.environ.get("PROTOPS_REGISTRY"))
            ecr_login_for(image)
            return image, read_image_metadata(image)
        return None, default_compute(args.model_endpoint).client_factory(args.model_endpoint).metadata()
    except ValueError as exc:   # SubmitError: no Docker, no image, an image that printed no metadata
        raise CliError(str(exc)) from None


def cmd_run_status(args, ctx: Context) -> None:
    """`protops run status <id>`: progress, elapsed, ETA and report link (`status.format_status`)."""
    if ctx.remote:   # the API builds the same text
        reply = ctx.remote.get(f"/api/v1/runs/{args.run_id}/status")
        ctx.print(reply["text"])
        ctx.print(f"web:     {dashboard_url({'PROTOPS_API_URL': ctx.remote.url}).rstrip('/')}/#/runs/{reply['hid']}   (logs, results, report)")
        return
    ctx.print(format_status(get_run(ctx.session, _run_id(ctx, args.run_id)), ctx.now()))


def cmd_run_token(args, ctx: Context) -> None:
    """`protops run token RUN-n`: a run token for that run, made by the API at `PROTOPS_API_URL` (as `PROTOPS_API_KEY`
    if it has one). Prints just the token, so a script can `export PROTOPS_API_TOKEN=$(protops run token RUN-7)`
    and start a runner by hand; `protops runner start` does the same for you."""
    from protops_launchers import LauncherError
    from protops_launchers.api import mint_runner_token

    if not os.environ.get("PROTOPS_API_URL"):
        raise CliError(NO_API)
    try:
        ctx.print(mint_runner_token(os.environ, args.run_id))
    except LauncherError as exc:
        raise CliError(str(exc)) from None


def cmd_run_wait(args, ctx: Context) -> int | None:
    """`protops run wait <id> [--timeout 30m]`: block until the run ends, then print its final
    status line; exits 1 if it didn't succeed (or the timeout passed), so scripts can chain on it.
    A failed run also prints its error; a cancelled one just its status line."""
    if ctx.remote:
        return _wait_remote(args, ctx)
    run_id, waited = _run_id(ctx, args.run_id), 0.0
    limit = parse_duration(args.timeout) if args.timeout else None
    while True:
        ctx.session.expire_all()  # a runner elsewhere moves it on
        run = get_run(ctx.session, run_id)
        if run.status in TERMINAL_RUN_STATUSES:
            break
        if limit is not None and waited >= limit:
            raise TimeoutError(f"{run.hid} still {run.status} after {args.timeout}")
        ctx.sleep(WAIT_POLL_S)
        waited += WAIT_POLL_S
    ctx.print(f"{run.hid} {run.status} — {run.produced_count:,} produced")
    if run.status == "cancelled":  # someone asked for it: not an error, but not a success to chain on
        return 1
    if run.status != "succeeded":
        raise RuntimeError(f"{run.hid} {run.status}: {run.error_summary or 'no error recorded'}")
    return None


def _wait_remote(args, ctx: Context) -> int | None:
    """`run wait` against the API: poll its status until the run ends; the same words and exit codes."""
    waited, limit, hinted = 0.0, parse_duration(args.timeout) if args.timeout else None, False
    while True:
        state = ctx.remote.get(f"/api/v1/runs/{args.run_id}/status")
        if state["terminal"]:
            break
        if state["status"] == "queued" and waited >= WAIT_QUEUED_HINT_S and not hinted:   # submit only queues: a forgotten start looks like a hang
            hinted = True
            print(f"{state['hid']} is still queued after {WAIT_QUEUED_HINT_S:.0f} s. If no runner was started for it: protops runner start --run {state['hid']}"
                  " (Ctrl-C stops waiting, not the run)", file=sys.stderr)
        if limit is not None and waited >= limit:
            raise TimeoutError(f"{state['hid']} still {state['status']} after {args.timeout}")
        ctx.sleep(WAIT_POLL_S)
        waited += WAIT_POLL_S
    ctx.print(f"{state['hid']} {state['status']} — {state['produced_count']:,} produced")
    if state["status"] == "cancelled":
        return 1
    if state["status"] != "succeeded":
        raise RuntimeError(f"{state['hid']} {state['status']}: {state['error_summary'] or 'no error recorded'}")
    return None


def cmd_run_logs(args, ctx: Context) -> None:
    """`protops run logs <id> [--shard I] [-f] [--model | --runner]`: the runner's and the models'
    output, merged by time, from storage. `--shard` keeps one shard's model log; `-f` keeps
    printing new lines until the run ends."""
    if ctx.remote:
        return _logs_remote(args, ctx)
    run_id, printed = _run_id(ctx, args.run_id), {}   # lines printed so far, per source: by position, not content
    while True:
        ctx.session.expire_all()
        run = get_run(ctx.session, run_id)
        if args.shard is not None and args.shard not in {shard.shard_index for shard in run.shards}:
            raise CliError(f"{run.hid} has no shard {args.shard} (it has {len(run.shards)})")
        ended = run.status in TERMINAL_RUN_STATUSES  # read before the logs: their last lines come before it ends
        new = []
        sources = read_sources(ctx.storage, run, model=not args.runner, runner=not args.model, shard_index=args.shard)
        for source, lines in sources.items():
            new += lines[printed.get(source, 0):]
            printed[source] = len(lines)
        for line in merge(new):
            ctx.print(line.format())
        if not args.follow or ended:
            return
        ctx.sleep(WAIT_POLL_S)


def _logs_remote(args, ctx: Context) -> None:
    """`run logs` against the API: the same merge and `-f` loop, the lines read by the API from its storage."""
    from protops_service.views.logs import LogLine

    printed = {}
    while True:
        reply = ctx.remote.get(f"/api/v1/runs/{args.run_id}/logs", shard=args.shard,
                               model_only="true" if args.model else None, runner_only="true" if args.runner else None)
        new = []
        for source, entries in reply["sources"].items():
            lines = [LogLine(datetime.fromisoformat(entry["time"]), source, entry["text"]) for entry in entries]
            new += lines[printed.get(source, 0):]
            printed[source] = len(lines)
        for line in merge(new):
            ctx.print(line.format())
        if not args.follow or reply["ended"]:
            return
        ctx.sleep(WAIT_POLL_S)


def cmd_run_shell(args, ctx: Context) -> None:
    """`protops run shell <id> [--shard I] [--runner]`: a shell in the container of the run's model
    (or its runner), wherever the DB says it is: here, or on the lab box over ssh;
    also a failed shard's model while its runner holds it (`--hold-on-failure`)."""
    from protops_launchers import get_launcher
    from protops_launchers.shell import ShellTarget, resolve_shell_target

    if ctx.remote:   # the API says where the container is; this machine opens it
        try:
            reply = ctx.remote.get(f"/api/v1/runs/{args.run_id}/shell-target", runner="true" if args.runner else None,
                                   shard=args.shard, this_host=os.environ.get("RUNNER_HOST") or socket.gethostname())
        except ValueError as exc:
            raise CliError(str(exc)) from None
        target = ShellTarget(**reply)
    else:
        target = resolve_shell_target(ctx.session, get_run(ctx.session, _run_id(ctx, args.run_id)), runner=args.runner,
                                      shard_index=args.shard)
    argv = get_launcher(target.launcher, target=target.where).shell_command(target.container)
    print(f"protops: {target.shard} on {target.host}: {' '.join(argv[:4])}", file=sys.stderr)
    code = ctx.interactive(argv)
    if code:
        raise RuntimeError(f"the shell exited with {code}")


def cmd_run_result(args, ctx: Context) -> None:
    """`protops run result <id> [--format fasta|csv|json] [--out FILE]`: the run's outputs (`results.py`) on
    stdout, or in FILE; on stderr, each input bleaching skipped, with its reason."""
    if ctx.remote:   # the API builds the data and the notes
        reply = ctx.remote.get(f"/api/v1/runs/{args.run_id}/result", format=args.format)
        body, notes = reply["body"], reply["notes"]
    else:
        from protops_service.reads import result_reply

        reply = result_reply(ctx.session, get_run(ctx.session, _run_id(ctx, args.run_id)), args.format)
        body, notes = reply.body, reply.notes
    if args.out:
        Path(args.out).write_text(body)
        print(f"protops: saved {args.format} to {args.out}", file=sys.stderr)
    else:
        ctx.out.write(body)
        if args.format == "fasta" and sys.stdout.isatty():
            print("protops: tip: scores as a table, saved to a file: --format csv --out scores.csv", file=sys.stderr)
    for note in notes:   # on stderr: stdout stays the data, for pipes and files
        print(note, file=sys.stderr)


def cmd_run_list(args, ctx: Context) -> None:
    """`protops run list [--status] [--model]`: runs, newest first, one per line."""
    if ctx.remote:
        ctx.print(ctx.remote.get("/api/v1/runs", status=args.status, model=args.model)["text"])
        return
    ctx.print(format_run_list(list_runs(ctx.session, status=args.status, model=args.model)))


def cmd_run_reproduce(args, ctx: Context) -> None:
    """`protops run reproduce RUN-n [--rebuild]`: the same run again, against the recorded images."""
    from protops_cli.reproduce import reproduce

    if not ctx.remote:
        raise CliError(NO_API)
    try:
        reproduce(ctx.remote, args.run_id, rebuild=args.rebuild, say=ctx.print, user=protops_user())
    except (ValueError, LookupError) as exc:
        raise CliError(str(exc)) from None


def cmd_run_cancel(args, ctx: Context) -> None:
    """`protops run cancel <id>`: a run nothing has started is `cancelled` at once; a started one
    goes `cancelling`, and whoever drives it stops the model at its next poll."""
    if ctx.remote:   # the API cancels, and says what happened
        try:
            ctx.print(ctx.remote.post(f"/api/v1/runs/{args.run_id}/cancel")["text"])
        except ValueError as exc:   # already over, nothing held
            raise CliError(str(exc)) from None
        return
    run_id = _run_id(ctx, args.run_id)
    try:
        run = cancel_run(ctx.session, run_id)
    except ValueError as exc:   # already over; it may still hold a failed model (--hold-on-failure)
        holding = end_holds(ctx.session, run_id)
        if not holding:
            raise CliError(str(exc)) from None
        ctx.session.commit()
        ctx.print(f"{exc}; ended the hold of {', '.join(r.hid for r in holding)}: its model is stopped at its next look")
        return
    ctx.session.commit()
    if run.status == "cancelled":
        ctx.print(f"cancelled {format_handle(run)} — it had not started")
    else:
        ctx.print(f"cancelling {format_handle(run)} — the orchestrator stops at its next poll")


def cmd_runner_run(args, ctx: Context) -> None:
    """`protops runner run --run RUN-n [--shard I] [--gpu G --force]`: serve that run here, in the
    foreground. Prints why it stopped (`done`, `stopped`, `sigterm`, `lost_claim`). This machine holds
    a run token and the API's address, nothing else: without `PROTOPS_API_TOKEN` it asks the API for one."""
    from protops_app.runner_main import run_over_api
    from protops_launchers.api import mint_runner_token
    from protops_launchers.base import LauncherError
    from protops_runner.runner import RunnerSetupError

    if not os.environ.get("PROTOPS_API_URL"):
        raise CliError(NO_API)
    env = dict(os.environ)
    try:
        if not env.get("PROTOPS_API_TOKEN"):   # a runner in your own terminal: you ask the API for its token
            env["PROTOPS_API_TOKEN"] = mint_runner_token(env, args.run)
        ctx.print(f"runner stopped: {run_over_api(args, env)}")
    except (RunnerSetupError, LauncherError) as exc:
        raise CliError(str(exc)) from None


def cmd_runner_start(args, ctx: Context) -> None:
    """`protops runner start --run RUN-n [--shard I] [--n-parallel K] [--gpu G --force]`:
    ask the API to start a runner for the run with its launcher and wait until it registers; prints
    `RNR-n started (local, <container>)`."""
    if ctx.start_runner is _default_start_runner and not os.environ.get("PROTOPS_API_URL"):   # say it before any DB lookup
        raise CliError(NO_API)
    if args.spot_wait and not args.spot:
        raise CliError("--spot-wait is how long a --spot start may wait for capacity: add --spot")
    handle = (ctx.remote.get(f"/api/v1/runs/{args.run}/status")["hid"] if ctx.remote
              else format_handle(get_run(ctx.session, _run_id(ctx, args.run))))
    if args.dry_run:
        if not args.spot:
            raise CliError("--dry-run previews what spot costs: add --spot")
        if not ctx.remote:
            raise CliError(NO_API)
        ctx.print(ctx.remote.get(f"/api/v1/runs/{handle}/spot-prices", max_lifetime=args.max_lifetime)["text"])
        return
    flags = ["--run", handle]
    for name in ("shard", "gpu", "n_parallel", "wait", "hold_on_failure", "max_lifetime", "spot_wait"):
        value = getattr(args, name)
        if value is not None:
            flags += [f"--{name.replace('_', '-')}", str(value)]
    flags += [flag for flag, on in (("--force", args.force), ("--spot", args.spot)) if on]
    hid, launcher, ref = ctx.start_runner(handle, flags)
    ctx.print(f"{hid} started ({launcher}, {ref})")


def cmd_runners_list(args, ctx: Context) -> None:
    """`protops runners list [--run RUN-n] [--alive]`: runners, newest first, and what each works on."""
    if ctx.remote:
        ctx.print(ctx.remote.get("/api/v1/runners", run=args.run, alive="true" if args.alive else None)["text"])
        return
    run_id = _run_id(ctx, args.run) if args.run else None
    rows = [(r, runner_shards(ctx.session, r.id)) for r in list_runners(ctx.session, run_id=run_id, alive=args.alive)]
    ctx.print(format_runners(rows, db_now(ctx.session)) if rows else "no runners")


def cmd_runners_stop(args, ctx: Context) -> None:
    """`protops runners stop RNR-n [--now]`: drain it (finish, then exit); `--now` also hands its
    shards back at once and has its launcher stop it."""
    if ctx.remote:   # the API drains it and, with --now, has its launcher stop the container
        ctx.print(ctx.remote.post(f"/api/v1/runners/{args.runner_id}/stop", now="true" if args.now else None)["text"])
        return
    runner = get_by_handle(ctx.session, args.runner_id, expected="RNR")
    handed_back = stop_runner(ctx.session, runner.id, now=args.now)
    ctx.session.commit()
    if not args.now:
        ctx.print(f"{runner.hid} draining: it finishes what it holds, claims nothing new, then exits")
        return
    stopped = bool(runner.launch_ref and runner.launcher in launcher_names()
                   and get_launcher(runner.launcher).stop(runner.launch_ref))
    shards = ", ".join(s.hid for s in handed_back) or "nothing"
    how = "stopped" if stopped else f"not stopped here (no container {runner.launch_ref or 'to stop'} on this machine)"
    ctx.print(f"{runner.hid} {how}; handed back {shards}: it writes nothing more, another runner resumes from the cursor")


LOCAL_API_URL = "http://localhost:8000"   # where `docker compose up` serves the API and its web UI


def dashboard_url(env: Mapping[str, str]) -> str:
    """The web UI's address: the API at `PROTOPS_API_URL`, else the local compose default. With `PROTOPS_API_KEY` set
    the link carries `?key=`: the API trades it for a cookie on the first visit (`protops_config.apikey`).

    Example:
        >>> dashboard_url({"PROTOPS_API_URL": "https://hub.example.com/"})
        'https://hub.example.com/'
        >>> dashboard_url({"PROTOPS_API_KEY": "s3 cret"})
        'http://localhost:8000/?key=s3%20cret'
    """
    url = (env.get("PROTOPS_API_URL") or LOCAL_API_URL).rstrip("/") + "/"
    return f"{url}?key={quote(env['PROTOPS_API_KEY'], safe='')}" if env.get("PROTOPS_API_KEY") else url


def cmd_dashboard(args, ctx: Context) -> None:
    """`protops dashboard [--open]`: print the web UI's address (Workloads, the tables, the SQL console); `--open`
    also opens it in your browser."""
    url = dashboard_url(os.environ)
    ctx.print(url)
    if args.open and not ctx.open_url(url):
        print("protops: could not open a browser here: copy the address above", file=sys.stderr)


def cmd_login(args, ctx: Context) -> None:
    """`protops login --url URL [--key KEY]` / `--from protops_aws.env`: check the API, then remember it for every terminal
    (`protops_config.settings_file`). Replaces the `export`s of the setup guide."""
    from getpass import getpass

    from protops_cli.connect import check_hub
    from protops_compute.images import ecr_region
    from protops_config.settings_file import parse, save_settings

    given = parse(Path(args.settings_from).read_text()) if args.settings_from else {}
    url = args.url or given.get("PROTOPS_API_URL")
    if not url:
        raise CliError("login needs the API's address: `protops login --url https://… [--key …]`, or `--from protops_aws.env`")
    key = args.key or given.get("PROTOPS_API_KEY")   # never the environment's: that is the last hub's key
    hub = ctx.check_hub(url, key)
    if hub.reachable and not hub.key_ok and not key and sys.stdin.isatty():   # asked for here, never on a command line
        key = getpass("API key (hidden): ")
        hub = ctx.check_hub(url, key)
    if not hub.key_ok:
        raise CliError(f"not saved: {hub.problem}")
    registry = hub.registry or given.get("PROTOPS_REGISTRY")
    path = save_settings({"PROTOPS_API_URL": url.rstrip("/"), "PROTOPS_API_KEY": key, "PROTOPS_REGISTRY": registry,
                          "AWS_REGION": given.get("AWS_REGION") or ecr_region(registry)})
    ctx.print(f"logged in to {url.rstrip('/')}" + (f" (API code {hub.code[:12]})" if hub.code else ""))
    ctx.print(f"saved to {path}: every new terminal uses it. `protops whoami` shows where you are.")
    exported = os.environ.get("PROTOPS_API_URL")
    if exported and exported.rstrip("/") != url.rstrip("/") and "PROTOPS_API_URL" not in given:
        ctx.print(f"note: this terminal exports PROTOPS_API_URL={exported}: `protops` ignores it and uses this login, other tools "
                  "that read it do not (`unset PROTOPS_API_URL`)")


def cmd_whoami(args, ctx: Context) -> None:
    """`protops whoami`: which API this terminal talks to, as whom, whether it answers, and whether it runs your code."""
    from protops_cli.connect import describe
    from protops_config.settings_file import settings_path
    from protops_config.version import code_version

    url = os.environ.get("PROTOPS_API_URL")
    if not url:
        raise CliError(NO_API)
    source = str(ctx.settings_file) if ctx.settings_file else "this terminal's environment"
    hub = ctx.check_hub(url, os.environ.get("PROTOPS_API_KEY"))
    ctx.print(f"user:     {protops_user()}")
    for line in describe(hub, code_version(), source.replace(str(Path.home()), "~")):
        ctx.print(line)
    return None if hub.key_ok else 1


def cmd_sequences_import(args, ctx: Context) -> None:
    """`protops sequences import <file> [--format]`: add a FASTA/GenBank/CSV file's records to the
    catalog, one line per record: `SEQ-n`, length, organism."""
    from protops_catalog.importing import format_for, import_sequences

    try:
        fmt = args.format or format_for(args.file)
    except ValueError as exc:  # unknown suffix
        raise CliError(str(exc)) from None
    try:
        text = Path(args.file).read_text()
    except FileNotFoundError:
        raise CliError(f"{args.file}: file not found") from None
    except UnicodeDecodeError:
        raise ValueError(f"{args.file}: not UTF-8 text") from None  # bad input → exit 1, like the API's 422
    if ctx.remote:   # the API parses and stores it (422 for a bad file → exit 1, nothing kept)
        items = _upload(ctx, "/api/sequences/import", args.file, text, format=fmt)["items"]
        rows = [(item["hid"], len(item["sequence"]), item.get("organism")) for item in items]
    else:
        imported = import_sequences(ctx.session, text, fmt)  # InvalidFileError (a ValueError) → exit 1, nothing kept
        ctx.session.commit()
        rows = [(format_handle(row), len(row.sequence), row.organism) for row in imported]
    for handle, length, organism in rows:
        ctx.print(f"{handle:8}  {length:5} aa  {organism or '-'}")
    ctx.print(f"imported {len(rows)} sequence{'' if len(rows) == 1 else 's'} ({fmt})")


def cmd_structures_import(args, ctx: Context) -> None:
    """`protops structures import <file.pdb>`: store a PDB file in the catalog, unlinked to any
    sequence, and print its `STR-n` plus one line per chain."""
    from protops_catalog.importing import commit_or_discard, import_structure

    if not args.file.lower().endswith((".pdb", ".ent")):
        raise CliError(f"{args.file}: expected a .pdb or .ent file")
    try:
        text = Path(args.file).read_text()
    except FileNotFoundError:
        raise CliError(f"{args.file}: file not found") from None
    except UnicodeDecodeError:
        raise ValueError(f"{args.file}: not UTF-8 text") from None  # bad input → exit 1
    if ctx.remote:   # the API parses and stores it (422 for a bad file → exit 1, nothing stored)
        reply = _upload(ctx, "/api/structures/import", args.file, text, format="pdb")
        handle, title, chains = reply.get("hid") or reply["structure_id"], reply["metadata"].get("title"), reply["chains"]
    else:
        structure, record = import_structure(ctx.session, ctx.storage, text)   # InvalidFileError → exit 1, nothing stored
        commit_or_discard(ctx.session, ctx.storage, structure)
        handle, title, chains = format_handle(structure), record.metadata.get("title"), [asdict(chain) for chain in record.chains]
    ctx.print(f"{handle}  {title or args.file}")
    for chain in chains:
        ctx.print(f"  chain {chain['id']}: {len(chain['sequence']):4} residues{'' if chain['is_protein'] else ' (not protein)'}")


def _upload(ctx: Context, path: str, filename: str, text: str, **params) -> dict:
    """An import through the API; its refusal (a bad file, a file over the upload limit) is an error line, not a traceback."""
    try:
        return ctx.remote.post_file(path, Path(filename).name, text, **params)
    except ValueError as exc:
        raise CliError(str(exc)) from None


def cmd_structures_export(args, ctx: Context) -> None:
    """`protops structures export STR-n [--out FILE]`: the stored structure file (a PDB), to FILE or stdout.
    How you get a folded structure out of a fold run: `run result` lists its `STR-n`."""
    if ctx.remote:   # the API reads the file from its storage
        reply = ctx.remote.get(f"/api/v1/structures/{args.handle}/file")
        handle, fmt, content = reply["hid"], reply["format"], reply["content"]
    else:
        structure = get_by_handle(ctx.session, args.handle, expected="STR")
        handle, fmt, content = format_handle(structure), structure.format, ctx.storage.get(structure.storage_uri).decode()
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(content)
        ctx.print(f"wrote {args.out} ({handle}, {fmt})")
    else:
        ctx.out.write(content)


def cmd_images_push(args, ctx: Context) -> None:
    """`protops images push NAME [--to REGISTRY | ssh:USER@HOST]`: ship the runner image (`runner`) or
    a model's image to where runners run; prints what to use from now on."""
    from protops_launchers.images import push
    from protops_cli.progress import dots

    over_ssh = (args.to or "").startswith("ssh:")
    ctx.print(f"pushing {args.name} (this can take minutes)")
    with dots(ctx.out, "") if over_ssh else nullcontext():   # an ssh shipment is one silent pipe; a registry push reports its layers
        shipped = push(args.name, args.to, say=lambda line: ctx.print(f"  {line}"))
    if shipped.startswith("ssh:"):
        target, image = shipped[4:].split(" ", 1)
        ctx.print(f"{image} loaded on {target}")
    elif args.name == "runner":
        ctx.print(f"{shipped}\nan API setting, not a terminal one: the API starts runners from it when its own PROTOPS_IMAGE is {shipped} (by default it uses the image of its own commit)")
    elif args.to and args.to != os.environ.get("PROTOPS_REGISTRY"):   # not the hub's registry: the API cannot expand a short name
        ctx.print(f"{shipped}\nsubmit with: protops run submit --model {shipped} …")
    else:
        ctx.print(f"{shipped}\nsubmit with: protops run submit --model {model_images.short_name(shipped)} …   "
                  "(the newest push; `--model NAME:<commit>` pins an older one)")


def cmd_build(args, ctx: Context) -> int:
    """`protops build <model>`: build the image `protops-model-<model>:<commit>` (+ `:latest`) with `scripts/build_model.sh`.
    `protops build runner` builds the protops image itself (API + runners), stamped with this checkout's commit.

    Examples: `protops build mock_model`, `protops build runner`. Needs no API and no login; Docker builds it on this machine."""
    if args.model == "runner":
        return build_runner_image()
    if not args.model:
        folders = sorted(path.parent.name for path in (BUILD_SCRIPT.parents[1] / "models").glob("*/Dockerfile"))
        raise CliError(f"which model? `protops build <model>`, one of: runner {' '.join(folders)}")
    return run_checkout_script("build", BUILD_SCRIPT, [args.model])


def cmd_seed(args, ctx: Context) -> int:
    """`protops seed`: load the demo data (crambin, an ESM2 generate run and a score run) into this machine's database.

    Runs the compose `seed` service (the image's `seed` role), which needs DB credentials no terminal holds, so it works on
    the local stack from `protops up` only. Idempotent: running it twice adds nothing. Needs a protops checkout and Docker."""
    root = SCRIPTS.parent
    if not (root / "docker-compose.yml").is_file():
        print("protops: error: `protops seed` runs the compose `seed` service of a protops checkout; this install has none", file=sys.stderr)
        return 1
    return subprocess.run(["docker", "compose", "run", "--rm", "--build", "seed"], cwd=root).returncode


def cmd_structures_get(args, ctx: Context) -> int:
    """`protops structures get [STR-n …] [--run RUN-n] --out DIR`: download structure files from the hub."""
    from protops_cli.structures_get import get_structures

    if not ctx.remote:
        raise CliError(NO_API)
    if not args.ids and not args.run:
        raise CliError("say which structures: STR-n ids and/or --run RUN-n")
    return get_structures(ctx.remote, args.ids, args.run, Path(args.out), args.overwrite, ctx.print)


def cmd_models_list(args, ctx: Context) -> None:
    """`protops models list [--all] [--local]`: the models runners can get, one line each (`--all`: every image:tag).

    With a hub (`protops login`, `PROTOPS_API_URL`) these are the models in its registry or on its lab box, the
    ones `--model <name>` finds; `--local`, or no hub, lists the images built on this machine."""
    local_mode = not ctx.remote or args.local
    if not local_mode:
        groups = ctx.remote.get("/api/v1/models")["models"]
        none, hint = "no models pushed to the hub yet (protops images push <name>)", "(on the hub; --local: the images built on this machine)"
    else:
        images = model_images.list_images()
        groups = model_images.grouped(images)
        none, hint = "no protops-model-* images (build one: protops build <name>)", ""
    if not groups:
        ctx.print(none)
    elif args.all:
        ctx.print("\n".join(images if local_mode else (f"protops-model-{name}:{tag}" for name, tags in groups for tag in tags)))
    else:
        for name, tags in groups:
            more = f" +{len(tags) - 3} more" if len(tags) > 3 else ""
            ctx.print(f"{name:<22}{', '.join(tags[:3])}{more}")
        ctx.print("type the name after --model:  protops run submit --model <name> …     (--all: every image:tag)")
    if groups and hint:
        ctx.print(hint)


def cmd_models_inspect(args, ctx: Context) -> None:
    """`protops models inspect <model>`: run its local image on a free port, print its /metadata, and check
    its bleaching recipe against the registered steps. `<model>` is a short name
    (`mock-model`, `mock-model:<commit>`) or a full image from `protops models list --all`."""
    metadata = model_images.inspect_image(model_images.resolve_image(args.image, model_images.list_images()))
    ctx.print(json.dumps(metadata, indent=2))
    ctx.print(recipe_check(metadata.get("prep") or []))


def recipe_check(recipe: list[dict]) -> str:
    """One line on whether a model's recipe only uses registered steps and settings.

    Example:
        >>> recipe_check([{"step": "strip_gaps"}, {"step": "polish"}])
        "bleaching recipe: INVALID, unknown bleaching step 'polish'; registered: ..."
    """
    try:
        validate_recipe(recipe)
    except ValueError as exc:
        return f"bleaching recipe: INVALID, {exc}"
    return f"bleaching recipe: ok ({' → '.join(entry['step'] for entry in recipe)})"


def build_parser() -> argparse.ArgumentParser:
    """Declare every `protops` command, its flags, and the function that runs it.

    The command line is a **two-level tree**: a *group*, then a *command* inside it::

        protops run       submit | prep | status | wait | logs | shell | result | list | cancel
        protops sequences  import
        protops structures import | get
        protops images    push
        protops models    list | inspect
        protops runner    run | start
        protops runners   list | stop
        protops dashboard           (a single command, no group)

    Each leaf (a group + command pair, e.g. `run submit`) gets:

    1. its own sub-parser, so it only accepts its own flags (`--task` means nothing
       to `run list`);
    2. its flags and positional arguments, with the help text `--help` shows;
    3. **its handler, attached with `set_defaults(func=cmd_…)`.** That's how dispatch
       works here: when argparse matches a leaf, it copies that leaf's defaults onto
       the parsed `args`, so `args.func` *is* the matched command's handler.
       `main()` then just calls `args.func(args, ctx)`, with no if/else over names.

    Rules argparse enforces for us, before any handler runs (bad input → usage
    message, exit 2):

    - a group and a command are required (`required=True`), so `protops` or
      `protops run` alone prints usage instead of doing nothing;
    - `--sequences` / `--structures` take exactly ONE value (no `nargs`), which is the
      "one value per slot" rule: `--structures a.pdb b.pdb`
      fails with "unrecognized arguments: b.pdb";
    - `run submit` needs exactly one of `--model` / `--model-endpoint` (a required
      mutually exclusive group);
    - `--task` and `--format` only accept their listed choices.

    What argparse can't check is left to the handler: e.g. a `run_id` may be `RUN-7`
    or a uuid, and turning `RUN-7` into a run needs the database (`_run_id`).

    Example:
        >>> args = build_parser().parse_args(["run", "status", "RUN-7"])
        >>> args.func is cmd_run_status, args.run_id
        (True, 'RUN-7')
    """
    parser = argparse.ArgumentParser(prog="protops")
    groups = parser.add_subparsers(dest="group", required=True)  # level 1: run | sequences | structures | models

    # ── protops run … ────────────────────────────────────────────────────────────
    run = groups.add_parser("run", help="submit and track model runs").add_subparsers(dest="command", required=True)

    submit = run.add_parser("submit", help="queue a run (starts nothing); prints RUN-n, its uuid and how to run it")
    target = submit.add_mutually_exclusive_group(required=True)  # exactly one of the two
    target.add_argument("--model", help="the model: a name like mock-model (newest push), mock-model:<commit> or mock-model@sha256:<digest>; "
                        "`protops models list` shows the names you have")
    target.add_argument("--model-endpoint", help="an already-running model container (local dev)")
    submit.add_argument("--task", required=True, choices=task_names(), help="what to do: generate new sequences, or score existing ones")
    submit.add_argument("--sequences", metavar="VALUE",
                        help="ONE value: SEQ-n | uuid | seq:<residues> | x.fasta | ids.txt | RUN-n")
    submit.add_argument("--structures", metavar="VALUE",
                        help="ONE value: STR-n | uuid | x.pdb | ids.txt | RUN-n "
                             "(N sequences × N structures pair by position; × 1 shares it)")
    submit.add_argument("--gpu", metavar="TYPE[:N]", help="GPU the run needs: A10G, A100:4 or any (default: none = CPU)")
    submit.add_argument("--start-runner", action="store_true",
                        help="then start a runner for it (`protops runner start --run`; the API's launcher decides where)")
    submit.add_argument("--n-parallel", type=int, metavar="K", help="with --start-runner: K shards at once")
    submit.add_argument("--shards", type=int, metavar="N",
                        help="split the input items into N shards that can run in parallel (default 1)")
    submit.add_argument("--param", action="append", default=[], metavar="KEY=VALUE",
                        help="a model parameter; KEY=@FILE reads the value from a file (e.g. msa=@x.a3m)")  # repeatable → a list
    submit.add_argument("--prep", action="append", default=[], metavar="STEP.SETTING=VALUE",
                        help="change a setting of the model's bleaching recipe for this run (`run prep` shows the recipe)")
    # When `run submit` is matched, argparse copies this default onto the parsed args:
    # `args.func = cmd_run_submit`. main() then runs `args.func(args, ctx)`.
    submit.set_defaults(func=cmd_run_submit)

    prep = run.add_parser("prep", help="preview what bleaching would send a model (nothing is kept)")
    prep_model = prep.add_mutually_exclusive_group(required=True)
    prep_model.add_argument("--model", help="a model image: its recipe is read without loading the model (~1 s)")
    prep_model.add_argument("--model-endpoint", help="a running model container whose recipe to use")
    prep.add_argument("--sequences", metavar="VALUE", help="ONE value, as for run submit")
    prep.add_argument("--structures", metavar="VALUE", help="ONE value, as for run submit")
    prep.add_argument("--prep", action="append", default=[], metavar="STEP.SETTING=VALUE",
                      help="change a recipe setting, as for run submit")
    prep.set_defaults(func=cmd_prep)

    status = run.add_parser("status", help="progress, elapsed, eta")
    status.add_argument("run_id", help="RUN-n or a run uuid")
    status.set_defaults(func=cmd_run_status)

    wait = run.add_parser("wait", help="block until the run ends; exit 1 unless it succeeded")
    wait.add_argument("run_id", help="RUN-n or a run uuid")
    wait.add_argument("--timeout", metavar="DURATION", help="give up after this long (30m, 2h)")
    wait.set_defaults(func=cmd_run_wait)

    logs = run.add_parser("logs", help="the runner's and the model's output, merged by time")
    logs.add_argument("run_id", help="RUN-n or a run uuid")
    logs.add_argument("-f", "--follow", action="store_true", help="keep printing new lines until the run ends")
    logs.add_argument("--shard", type=int, metavar="I", help="only this shard's model log (and the runner's)")
    which = logs.add_mutually_exclusive_group()
    which.add_argument("--model", action="store_true", help="only the model containers' output")
    which.add_argument("--runner", action="store_true", help="only the runner's (claims, polls, errors)")
    logs.set_defaults(func=cmd_run_logs)

    shell = run.add_parser("shell", help="a shell in the container of the run's model (or --runner)")
    shell.add_argument("run_id", help="RUN-n or a run uuid")
    shell.add_argument("--shard", type=int, metavar="I", help="which shard, when several are running")
    shell.add_argument("--runner", action="store_true", help="the runner's container instead of the model's")
    shell.set_defaults(func=cmd_run_shell)

    result = run.add_parser("result", help="a run's outputs")
    result.add_argument("run_id", help="RUN-n or a run uuid")
    result.add_argument("--format", choices=FORMATS, default="fasta")
    result.add_argument("--out", metavar="FILE", help="write the result to this file instead of the screen")
    result.set_defaults(func=cmd_run_result)

    listing = run.add_parser("list", help="recent runs")
    listing.add_argument("--status")
    listing.add_argument("--model")
    listing.set_defaults(func=cmd_run_list)

    token = run.add_parser("token", help="a run token for RUN-n from the API (PROTOPS_API_URL): what a runner machine holds")
    token.add_argument("run_id", help="RUN-n or a run uuid")
    token.set_defaults(func=cmd_run_token)

    reproduce = run.add_parser("reproduce", help="the same run again: same inputs, shards and recorded model image")
    reproduce.add_argument("run_id", help="RUN-n or a run uuid")
    reproduce.add_argument("--rebuild", action="store_true",
                           help="if the model image is gone, rebuild it from the commit it was built from")
    reproduce.set_defaults(func=cmd_run_reproduce)

    cancel = run.add_parser("cancel", help="stop a run")
    cancel.add_argument("run_id", help="RUN-n or a run uuid")
    cancel.set_defaults(func=cmd_run_cancel)

    # ── protops sequences … ──────────────────────────────────────────────────────
    sequences = groups.add_parser("sequences", help="the sequence catalog").add_subparsers(dest="command", required=True)

    seq_import = sequences.add_parser("import", help="add a FASTA/GenBank/CSV file's records to the catalog")
    seq_import.add_argument("file", help=".fasta/.fa/.faa, .gb/.gbk/.gp/.gpff/.genbank or .csv")
    seq_import.add_argument("--format", choices=["fasta", "genbank", "csv"],
                            help="override the format the file's suffix implies")
    seq_import.set_defaults(func=cmd_sequences_import)

    # ── protops structures … ─────────────────────────────────────────────────────
    structures = groups.add_parser("structures", help="the structure catalog").add_subparsers(dest="command", required=True)

    str_import = structures.add_parser("import", help="store a PDB file in the catalog; prints STR-n and its chains")
    str_import.add_argument("file", help=".pdb or .ent")
    str_import.set_defaults(func=cmd_structures_import)

    str_get = structures.add_parser("get", help="download structure files from the hub: by STR-n id and/or --run RUN-n")
    str_get.add_argument("ids", nargs="*", metavar="STR-n", help="structure handles")
    str_get.add_argument("--run", metavar="RUN-n", help="every structure this run produced")
    str_get.add_argument("--out", required=True, metavar="DIR", help="where to save them as STR-n.pdb|cif (created if missing)")
    str_get.add_argument("--overwrite", action="store_true", help="replace files already in DIR (default: skip them)")
    str_get.set_defaults(func=cmd_structures_get)

    str_export = structures.add_parser("export", help="write a stored structure file (e.g. a fold's PDB) to a file or stdout")
    str_export.add_argument("handle", help="STR-n")
    str_export.add_argument("--out", metavar="FILE", help="where to write it (default: stdout)")
    str_export.set_defaults(func=cmd_structures_export)

    # ── protops models … ─────────────────────────────────────────────────────────
    images = groups.add_parser("images", help="ship runner and model images to where runners run").add_subparsers(
        dest="command", required=True)
    images_push = images.add_parser("push", help="push an image to a registry, or load it on a machine over ssh")
    images_push.add_argument("name", help="runner, a model name (esm-if, mock-model) or an image")
    images_push.add_argument("--to", metavar="REGISTRY|ssh:USER@HOST",
                             help="a registry (default PROTOPS_REGISTRY, e.g. ghcr.io/you) or ssh:user@host")
    images_push.set_defaults(func=cmd_images_push)

    models = groups.add_parser("models", help="local model images").add_subparsers(dest="command", required=True)

    models_list = models.add_parser("list", help="the models runners can get (the hub's, or yours): the names to type after --model")
    models_list.add_argument("--all", action="store_true", help="every image:tag, not one line per model")
    models_list.add_argument("--local", action="store_true", help="the images built on this machine, even when you are logged in to a hub")
    models_list.set_defaults(func=cmd_models_list)

    inspect = models.add_parser("inspect", help="run an image and print its /metadata")
    inspect.add_argument("image")
    inspect.set_defaults(func=cmd_models_inspect)

    # ── protops runner … ─────────────────────────────────────────────────────────
    runner = groups.add_parser("runner", help="start a runner for a queued run (`start`), or serve one here in the foreground (`run`)").add_subparsers(
        dest="command", required=True)
    runner_run = runner.add_parser("run", help="serve one run here, in the foreground, then exit")
    add_runner_arguments(runner_run)
    runner_run.set_defaults(func=cmd_runner_run)
    runner_start = runner.add_parser("start", help="start a runner for a run with a launcher; wait until it is up")
    add_runner_arguments(runner_start)
    runner_start.add_argument("--dry-run", action="store_true",
                              help="with --spot: print what spot costs right now and your spot quota, start nothing")
    runner_start.set_defaults(func=cmd_runner_start)

    # ── protops runners … ────────────────────────────────────────────────────────
    runners = groups.add_parser("runners", help="the runners there are, and stopping them").add_subparsers(
        dest="command", required=True)
    runners_list = runners.add_parser("list", help="runners, newest first, and what each works on")
    runners_list.add_argument("--run", metavar="RUN-n", help="only those serving this run")
    runners_list.add_argument("--alive", action="store_true", help="only live ones (not stopped or silent)")
    runners_list.set_defaults(func=cmd_runners_list)
    runners_stop = runners.add_parser("stop", help="drain a runner; --now: hand its shards back and stop it")
    runners_stop.add_argument("runner_id", metavar="RNR-n")
    runners_stop.add_argument("--now", action="store_true", help="hand its shards back at once and stop it")
    runners_stop.set_defaults(func=cmd_runners_stop)

    # ── protops dashboard ────────────────────────────────────────────────────────
    dashboard = groups.add_parser("dashboard", help="print the web UI's address (with ?key= when there is a key); --open opens it")
    dashboard.add_argument("--open", action="store_true", help="also open it in your browser")
    dashboard.set_defaults(func=cmd_dashboard)

    # ── protops up ───────────────────────────────────────────────────────────────
    up = groups.add_parser("up", add_help=False, help="start protops: on this machine (Postgres, the API, the web UI), --lab for a lab box, --aws for the cloud hub (flags of scripts/up.sh)")
    for flag in ("--lab", "--aws"):   # `main` hands `up …` to the script before parsing; these only let `build_parser` (and the docs test) accept its flags
        up.add_argument(flag, action="store_true")
    for flag in ("--region", "--gpus", "--gpu-type", "--database-url"):
        up.add_argument(flag)

    # ── protops build ────────────────────────────────────────────────────────────
    build = groups.add_parser("build", help="build a model's image from models/<name>/ (runs scripts/build_model.sh)")
    build.add_argument("model", nargs="?", help="`runner` (the protops image, stamped with this commit) or a model's folder under models/, e.g. mock_model (left out: lists them)")
    build.set_defaults(func=cmd_build)

    # ── protops seed ─────────────────────────────────────────────────────────────
    groups.add_parser("seed", help="load the demo data into the local database (idempotent; the compose `seed` service)").set_defaults(func=cmd_seed)

    # ── protops infra ────────────────────────────────────────────────────────────
    infra = groups.add_parser("infra", help="create (same as `up --aws`) or remove the cloud hub in your AWS account (scripts/cloud/apply.sh, destroy.sh)").add_subparsers(
        dest="command", required=True)
    for name, text in (("apply", "create the hub (≈ $45/month while it exists): protops infra apply aws [--region R]"),
                       ("destroy", "remove the hub, its database and bucket, after a confirmation: protops infra destroy aws [--region R] [--state]")):
        sub = infra.add_parser(name, add_help=False, help=text)   # `main` hands `infra apply|destroy …` to the script before parsing;
        sub.add_argument("rest", nargs=argparse.REMAINDER)        # this only lets `build_parser` (and the docs test) accept the same words

    # ── protops login / whoami ───────────────────────────────────────────────────
    login = groups.add_parser("login", help="connect this terminal to an API once (remembered for every new terminal)")
    login.add_argument("--url", help="the API's address, e.g. http://lab-1:8000 or https://….sslip.io")
    login.add_argument("--key", help="the API key (left out: asked for, hidden, when the API wants one)")
    login.add_argument("--from", dest="settings_from", metavar="FILE", help="take the address and key from a file such as the cloud's protops_aws.env")
    login.set_defaults(func=cmd_login)
    groups.add_parser("whoami", help="which API you are connected to, whether it answers, and whether it runs your code").set_defaults(func=cmd_whoami)
    groups.add_parser("down", help="does not stop anything: says how to stop protops without losing data").set_defaults(func=cmd_down)

    return parser


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"   # this checkout's; the Docker image has none
UP_SCRIPT = SCRIPTS / "up.sh"
BUILD_SCRIPT = SCRIPTS / "build_model.sh"
INFRA_SCRIPTS = {"apply": SCRIPTS / "cloud" / "apply.sh", "destroy": SCRIPTS / "cloud" / "destroy.sh"}


def run_checkout_script(command: str, script: Path, extra: list[str]) -> int:
    """Run `protops <command>` as one of this checkout's scripts with the user's arguments, in the caller's folder; return its exit code."""
    if not script.is_file():
        print(f"protops: error: `protops {command}` runs scripts/{script.name} from a protops checkout; this install has none", file=sys.stderr)
        return 1
    return subprocess.run([str(script), *extra]).returncode


def build_runner_image() -> int:
    """`protops build runner`: build `protops:latest` (the API and runner image) with this checkout's commit baked in.

    The image has no `.git`, so the commit travels as `--build-arg GIT_SHA` and ends up in `PROTOPS_GIT_SHA` and an image
    label: every run records it (`runs.git_sha`), which is how a result can say what code made it. Same build as `scripts/up.sh`."""
    root = SCRIPTS.parent
    if not (root / "docker-compose.yml").is_file():
        print("protops: error: `protops build runner` builds from a protops checkout; this install has none", file=sys.stderr)
        return 1
    git = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True)
    sha = git.stdout.strip() if git.returncode == 0 else "unknown"
    print(f"building protops:latest stamped with commit {sha[:12]} (uncommitted changes are built too, but the commit does not show them)", file=sys.stderr)
    return subprocess.run(["docker", "compose", "build", "--build-arg", f"GIT_SHA={sha}", "api"], cwd=root).returncode


def run_infra(command: str, extra: list[str]) -> int:
    """`protops infra apply|destroy aws [--region R] [--state]`: create or remove the cloud hub with this checkout's `scripts/cloud/` scripts.

    Every argument goes to the script unchanged (a leading `--region` or `-h` too), and so does the environment (`BUDGET_EMAIL`,
    `API_DOMAIN`, `DRY_RUN=1`). `apply` bills about $45/month while the hub exists; `destroy` deletes its database and bucket and asks
    you to confirm first.

    Examples: `BUDGET_EMAIL=me@x.org protops infra apply aws --region us-east-2`, `protops infra destroy --region us-east-2 aws`."""
    return run_checkout_script(f"infra {command}", INFRA_SCRIPTS[command], extra)


def run_up(extra: list[str]) -> int:
    """`protops up [--lab | --aws [--region R]] [--gpus L] [--gpu-type T] [--help]`: run this checkout's `scripts/up.sh` with the same arguments;
    `--aws` runs `scripts/cloud/apply.sh aws` instead (the cloud hub, ≈ $45/month while it exists).

    Handled before argparse because the flags are the script's, not ours. Needs no API and no login.

    Examples: `protops up`, `protops up --lab --gpus 0,1`, `BUDGET_EMAIL=me@x.org protops up --aws --region us-east-2`."""
    if "--aws" in extra:   # the cloud hub: scripts/cloud/apply.sh (`--region R` and the rest are its own)
        return run_checkout_script("up --aws", INFRA_SCRIPTS["apply"], ["aws", *(a for a in extra if a != "--aws")])
    return run_checkout_script("up", UP_SCRIPT, extra)


DOWN_ADVICE = """protops down does nothing, on purpose: stopping the wrong thing loses data. Do it where the thing runs:

  this machine (laptop or lab box)  docker compose stop      stops the containers, keeps the database and run files
                                    docker compose down      also removes the containers; NEVER add -v, it deletes the database
                                    (with the models/dev profiles: README, "Shutting everything down")
  the cloud hub                     scripts/cloud/destroy.sh aws    deletes the hub, its database and bucket (a final snapshot is kept): read what it asks
  a rented GPU VM                   protops run cancel RUN-n   releases the run's VM (it is also released when the run ends)"""


def cmd_down(args, ctx: Context) -> int:
    """`protops down`: print how to stop protops safely and exit 1; it never stops anything itself."""
    print(DOWN_ADVICE, file=sys.stderr)
    return 1


CHANGES_THINGS = (cmd_run_submit, cmd_run_cancel, cmd_runner_start)   # these print which API they act on


def main(argv: list[str] | None = None, ctx: Context | None = None) -> int:
    """Run one `protops …` command and return its exit code: 0 ok, 1 runtime error, 2 usage error.

    Called by `python -m protops_cli` (`__main__.py`), by the image's `cli` role
    (`entrypoint.py`), and by tests, which pass `argv` and a `Context` of fakes.
    """
    # Parse the command line into `args`. `argv=None` → argparse reads `sys.argv[1:]`.
    # On bad usage (unknown flag, missing --task, two values for --sequences, …) argparse
    # prints the usage and raises SystemExit(2) itself, so we never get past this line.
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["up"]:
        return run_up(argv[1:])
    if argv[:1] == ["infra"] and argv[1:2] in (["apply"], ["destroy"]):
        return run_infra(argv[1], argv[2:])
    args = build_parser().parse_args(argv)

    # The command's dependencies: DB session, storage, `sources` resolvers, `submit`.
    # Each is built lazily from env vars on first use; tests pass their own fakes.
    ctx = ctx or Context(remote=Remote.from_env(os.environ))
    if args.func in CHANGES_THINGS and ctx.remote:   # the settings may come from a file: say which API this is about to change
        print(f"-> {ctx.remote.url}", file=sys.stderr)

    try:
        # Dispatch: `args.func` is the handler build_parser() attached to the matched
        # leaf, e.g. `cmd_run_submit(args, ctx)` for `protops run submit …`. A handler may
        # return an exit code when it has already said everything (`run wait` on a cancelled run).
        code = args.func(args, ctx)

    except CliError as exc:
        # A usage mistake a handler found (e.g. "not a run: 'x'"): one line, exit 2.
        print(f"protops: {exc}", file=sys.stderr)
        return 2

    except (LookupError, ValueError, RuntimeError, TimeoutError, CliApiError) as exc:
        # An expected runtime failure: a run or handle not found (LookupError), bad input
        # from `sources` (ValueError), model or container trouble (RuntimeError, Timeout).
        if os.environ.get("PROTOPS_DEBUG"):
            raise  # PROTOPS_DEBUG=1: keep the full traceback when chasing a real bug
        print(f"protops: error: {exc}", file=sys.stderr)
        return 1

    return 0 if code is None else code  # success, unless the handler chose a code
