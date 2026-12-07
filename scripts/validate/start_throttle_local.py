"""Local check of the start throttle: the real API routes over real HTTP, a real Postgres, a slow stub launcher.

    DATABASE_URL=postgresql+psycopg2://… pipenv run python scripts/validate/start_throttle_local.py [--starts 8] [--limit 3] [--launch-s 5]

N threads each run the real CLI client (`start_runner_via_api`) at once. The stub launcher takes `--launch-s` seconds per start and
records how many starts are inside it at the same time. Passes when that number never exceeds `--limit`, every start succeeds
and the 429s were seen. Nothing is rented; Postgres must be disposable (the schema is migrated up, runs are added).
"""

import argparse
import socket
import threading
import time

import uvicorn
from alembic import command
from fastapi import FastAPI

from protops_catalog.api import get_session
from protops_compute.image_registry import Unchecked
from protops_config.config import ApiAuthConfig, LaunchConfig
from protops_db.database import make_engine, make_session_factory
from protops_db.migrations import alembic_config
from protops_db.runs import create_run
from protops_launchers.api import start_runner_via_api
from protops_service.registries import get_image_registry
from protops_service.routers.runner import install_error_handlers
from protops_service.routers.runs import get_launch_config, get_launcher_for, router
from protops_service.tokens import get_auth_config
from protops_wire.dto import LaunchRunner, LaunchStatus


class SlowCloud:
    """Looks like a renting launcher; `start` takes `launch_s` and counts the starts inside it."""
    name, rents_machines = "slowcloud", True

    def __init__(self, launch_s):
        self.launch_s, self.inside, self.peak, self.done, self.lock = launch_s, 0, 0, 0, threading.Lock()

    def start(self, run_hid, runner_args, env):
        with self.lock:
            self.inside += 1
            self.peak = max(self.peak, self.inside)
        time.sleep(self.launch_s)
        with self.lock:
            self.inside -= 1
            self.done += 1
        return f"slowcloud-{run_hid}"

    def alive(self, ref):
        return True

    def logs(self, ref):
        return []

    def stop(self, ref):
        return True


class NoRegistry:
    def lookup(self, ref):
        raise Unchecked("not needed here")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--starts", type=int, default=8)
    ap.add_argument("--limit", type=int, default=3)
    ap.add_argument("--launch-s", type=float, default=5.0)
    args = ap.parse_args()

    command.upgrade(alembic_config(), "head")
    engine = make_engine()
    with make_session_factory(engine)() as session:
        hids = [create_run(session, model_name="m", model_version="1", task="score", params={}).hid for _ in range(args.starts)]
        session.commit()

    cloud = SlowCloud(args.launch_s)
    app = FastAPI()
    app.include_router(router)
    install_error_handlers(app)
    app.dependency_overrides[get_auth_config] = lambda: ApiAuthConfig(secrets=("validate",))
    app.dependency_overrides[get_launch_config] = lambda: LaunchConfig(
        launcher="slowcloud", runner_api_url="http://api:8000", max_concurrent_starts=args.limit)
    app.dependency_overrides[get_launcher_for] = lambda: (lambda name, **options: cloud)
    app.dependency_overrides[get_image_registry] = lambda: (NoRegistry(), "r.io")
    # a runner that has "registered": the status route is the real one, so patch only what it reads
    import protops_service.routers.runs as runs_router
    runs_router.launching.launch_status = lambda *a, **k: LaunchStatus(
        alive=True, runners=[LaunchRunner(hid="RNR-1", status="running")], logs=[])

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.1)

    env, lines, results, t0 = {"PROTOPS_API_URL": f"http://127.0.0.1:{port}"}, [], {}, time.monotonic()

    def one(hid):
        try:
            results[hid] = ("ok", start_runner_via_api(env, hid, ["--run", hid], progress=lambda l: lines.append(l), tick_s=3600,
                                                       sleep=time.sleep))
        except Exception as exc:   # noqa: BLE001 - the report says what failed
            results[hid] = ("failed", str(exc))

    threads = [threading.Thread(target=one, args=(h,)) for h in hids]
    [t.start() for t in threads]
    [t.join() for t in threads]
    took = time.monotonic() - t0
    server.should_exit = True

    ok = sum(r[0] == "ok" for r in results.values())
    waits = sum("waiting" in l for l in lines)
    print(f"starts asked {args.starts}  limit {args.limit}  launcher time {args.launch_s}s each")
    print(f"succeeded {ok}/{args.starts}   peak starts inside the launcher: {cloud.peak}   '429 waiting' lines: {waits}   wall time {took:.0f}s")
    passed = ok == args.starts and cloud.peak <= args.limit and waits > 0
    print("PASS" if passed else "FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
