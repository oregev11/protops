"""The image's `runner` role, wired up: where a runner gets its port to the server.

A runner (`protops_runner`) is written against `protops_wire.RunnerPort` and imports no database
code (K8). Something has to choose the adapter and hand it over; that is this file,
the composition root of the `runner` role. It builds the HTTP adapter from `PROTOPS_API_URL` + `PROTOPS_API_TOKEN` and
reads no database or storage setting (`run_over_api`, K8). There is no other way to start a runner: the in-process
adapter over `DATABASE_URL` (`protops_service.LocalRunnerPort`) belongs to the API and to tests.
"""

import argparse
import os
import uuid

from protops_runner.runner import (
    RunnerSetupError, add_arguments, check_api, run_runner, runner_from_args,
)
from protops_storage import StorageBackend
from protops_wire import RunnerPort


def connect(env: dict = os.environ) -> tuple[RunnerPort, StorageBackend]:
    """The over-HTTP way: `(port, storage)` from `PROTOPS_API_URL` + `PROTOPS_API_TOKEN`.
    No database URL and no storage settings are read: the machine holds one run token. Both clients wait out a
    short API outage (`Patient…`) and share the token, so a refreshed one reaches both."""
    from protops_storage.api import ApiStorage
    from protops_storage.patient import PatientStorage
    from protops_wire.client import ApiClient
    from protops_wire.http_port import HttpRunnerPort
    from protops_wire.patient import PatientPort
    from protops_wire.token import TokenBox

    url, token = env.get("PROTOPS_API_URL"), env.get("PROTOPS_API_TOKEN")
    if not url or not token:
        raise RunnerSetupError("PROTOPS_API_URL and PROTOPS_API_TOKEN are both needed to run against the API")
    box = TokenBox(token)
    return PatientPort(HttpRunnerPort(ApiClient(url, box))), PatientStorage(ApiStorage(url, box))


def run_over_api(args, env: dict = os.environ) -> str:
    """Run a runner for `args.run` against the API: this machine holds a token, nothing else."""
    port, storage = connect(env)
    run = check_api(port, env)

    def resolve_run(value: str) -> uuid.UUID:
        if value not in (run.hid, str(run.id)):
            raise RunnerSetupError(f"this token is for {run.hid}, not {value}: a runner serves the run its token names")
        return run.id

    return run_runner(runner_from_args(args, storage, resolve_run, lambda run_id: port))


def main(argv: list[str]) -> str:
    """The image's `runner` role: `runner --run RUN-n [--shard I] [--n-parallel K] [--gpu G --force]`, with
    `PROTOPS_API_URL` and `PROTOPS_API_TOKEN` in the environment (a launcher sets both)."""
    parser = argparse.ArgumentParser(prog="protops runner run")
    add_arguments(parser)
    args = parser.parse_args(argv)
    try:
        return run_over_api(args)
    except RunnerSetupError as exc:
        raise SystemExit(f"protops runner: {exc}") from None
