"""The in-process adapter of `RunnerPort`: the service itself, called directly.

`LocalRunnerPort` *is* `RunnerService`; the second name says which role it plays. A runner given one
talks to the database through the service's transactions instead of over HTTP, so tests and a
no-API development mode run the same code the API runs. `HttpRunnerPort` is the other
adapter; one contract suite runs against both.

Example:
    >>> port = LocalRunnerPort(session_factory, run_id, storage)
    >>> port.get_run().hid
    'RUN-7'
"""

from protops_service.runner_service import RunnerService

LocalRunnerPort = RunnerService

__all__ = ["LocalRunnerPort"]
