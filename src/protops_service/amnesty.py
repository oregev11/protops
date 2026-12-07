"""After an API restart, runners that were alive just before it are alive now.

Liveness is judged on the DB's clock: a runner silent for `RUNNER_ALIVE_S` (30 s) is dead, its shard free for
a takeover. A runner can only beat through the API, so while the API is down for a minute every runner is
"silent", and the moment it comes back each of them would find its own beat stale (`lost`), stop its model, and
hand its shard over. `grant_amnesty` runs once at API start and stamps every runner that was `running` or
`draining` and beat within the last `window_s` as alive now, with its open GPU leases and its host. A runner that
really died in that window costs one extra `RUNNER_ALIVE_S` before its shard is taken over.

    PROTOPS_RESTART_AMNESTY_S=600   # the window (default 10 min); 0 turns the amnesty off
"""

import logging
import os
from collections.abc import Callable

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from protops_db.models import ComputeHost, ComputeLease
from protops_db.models import Runner as RunnerRow

log = logging.getLogger(__name__)
DEFAULT_WINDOW_S = 600.0


def window_s(env: dict = os.environ) -> float:
    return float(env.get("PROTOPS_RESTART_AMNESTY_S", DEFAULT_WINDOW_S))


def grant_amnesty(session_factory: Callable[[], Session], window: float | None = None) -> int:
    """Stamp the recently-alive runners (and their leases and hosts) alive now; returns how many runners.

    Example:
        >>> grant_amnesty(session_factory)
        3
    """
    window = window_s() if window is None else window
    if window <= 0:
        return 0
    with session_factory() as session:
        recent = (select(RunnerRow.id).where(RunnerRow.status.in_(("running", "draining")),
                                             RunnerRow.heartbeat_at > func.now() - func.make_interval(0, 0, 0, 0, 0, 0, window)))
        ids = list(session.scalars(recent))
        if not ids:
            return 0
        session.execute(update(RunnerRow).where(RunnerRow.id.in_(ids)).values(heartbeat_at=func.now()))
        session.execute(update(ComputeLease).where(ComputeLease.runner_id.in_(ids), ComputeLease.released_at.is_(None))
                        .values(heartbeat_at=func.now()))
        hosts = select(RunnerRow.host_id).where(RunnerRow.id.in_(ids))
        session.execute(update(ComputeHost).where(ComputeHost.id.in_(hosts)).values(last_seen_at=func.now()))
        session.commit()
    log.info("API start: %d runner(s) that beat in the last %.0f s count as alive", len(ids), window)
    return len(ids)
