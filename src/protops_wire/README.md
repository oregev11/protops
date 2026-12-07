# protops_wire

The contract between a **runner** (on a GPU machine) and the **server** ([runs and runners](../../docs/deep-dives/runs-and-runners.md)). It imports nothing that touches the DB or a storage backend, so a runner can import it freely.

| File | What it holds |
|---|---|
| `dto.py` | the pydantic models that cross the line (`RunInfo`, `ClaimedShard`, `PageReq`/`PageAck`, …) |
| `port.py` | `RunnerPort`, the Protocol with one method per server transaction |
| `client.py` | `ApiClient`: httpx with the token and protocol headers, retry with jittered backoff on 502/503/504 and connection errors, HTTP status → `PortError` family |
| `http_port.py` | `HttpRunnerPort`: `RunnerPort` over the API (every call of the port) |
| `token.py` | `TokenBox`: the one run token shared by the port and the storage client, so a refreshed token reaches both |
| `patient.py`, `compat.py` | `PatientPort`: wait out an `Unavailable` instead of failing a running shard (not for the heartbeat); `check_compatible`: refuse a server whose protocol does not overlap |
| `errors.py` | `PortError` and its family; a lost claim is a return value, not an error |
| `__init__.py` | `PROTOCOL_VERSION`, `MIN_PROTOCOL_VERSION` |

The port has two adapters: `LocalRunnerPort` (in-process, `protops_service`) and `HttpRunnerPort` (over the API,
here). One contract test suite (`tests/protops_service/test_runner_port_contract.py`) runs against both, the HTTP
leg against a real server on a free port.

```bash
PYTHONPATH=src pipenv run pytest tests/protops_wire -q     # round trips and the port's shape
```
