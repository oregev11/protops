"""protops image entrypoint — one image, multiple roles.

Role picked by the first CLI arg: `serve` (API server), `migrate`
(alembic upgrade head, then the SQL console's login from
CONSOLE_DATABASE_URL if set), `seed` (dev-only demo data, idempotent).
`runner --run RUN-n [--shard I] [--n-parallel K] [--gpu G --force]` (a runner:
serves that one run — claims its shards, starts each model next to itself on
its leased GPUs and runs the orchestrator loop for it), `cli …` (the
`protops` command line).
"""

import sys


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        raise SystemExit("usage: entrypoint.py <serve|migrate|seed|runner|cli>")

    role, *rest = argv
    if role == "serve":
        _serve()
    elif role == "migrate":
        _migrate()
    elif role == "seed":
        _seed()
    elif role == "runner":
        _runner(rest)
    elif role == "cli":
        _cli(rest)
    else:
        raise SystemExit(f"unknown role: {role!r} (expected serve|migrate|seed|runner|cli)")


def _serve() -> None:
    import os

    import uvicorn
    from sqlalchemy.exc import OperationalError

    from protops_db.database import make_engine
    from protops_db.schema_version import wait_for_schema

    try:
        # Refuse a database at another schema (it would fail later, obscurely), but give one that is merely not migrated yet a
        # minute: `scripts/up.sh` starts the API, then runs `migrate`.
        wait_for_schema(make_engine(), ours_name="this API", timeout_s=float(os.environ.get("PROTOPS_SCHEMA_WAIT_S", "60")))
    except OperationalError as exc:   # no database reachable yet: it fails on its own, with its own message
        print(f"warning: schema check skipped, database not reachable: {exc.orig}", file=sys.stderr)
    if os.environ.get("PROTOPS_LAUNCHER") == "skypilot":   # pin SkyPilot to the hub's VPC, group and profiles
        from protops_launchers import skyconfig

        skyconfig.write()
    uvicorn.run("protops_app.api:app", host="0.0.0.0", port=8000)


def _migrate() -> None:
    from protops_config.config import DatabaseConfig
    from protops_db.database import make_engine
    from protops_db.migrations import enable_login, upgrade_head

    upgrade_head()
    config = DatabaseConfig.from_env()
    if config.console_url:
        enable_login(make_engine(config.url), config.console_url)


def _runner(args: list[str]) -> None:
    from protops_app.runner_main import main as runner_main

    runner_main(args)


def _cli(args: list[str]) -> None:
    from protops_cli.main import main as cli_main

    raise SystemExit(cli_main(args))


def _seed() -> None:
    from protops_app.seed import seed

    seed()


if __name__ == "__main__":
    main()
