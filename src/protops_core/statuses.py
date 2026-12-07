"""Run and shard statuses, shared by every process.

A shard moves through the same statuses as its run. They live here, not in `protops_db`, so code
that must not import the database (a runner on a GPU machine, K8) can still name them;
`protops_db.models` re-exports both for the existing importers and for its CHECK constraints.

    >>> "cancelling" in RUN_STATUSES, "cancelling" in TERMINAL_RUN_STATUSES
    (True, False)
"""

RUN_STATUSES = ("queued", "running", "cancelling", "succeeded", "failed", "cancelled")
TERMINAL_RUN_STATUSES = ("succeeded", "failed", "cancelled")
