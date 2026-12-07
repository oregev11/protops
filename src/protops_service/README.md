# protops_service

The API-side half of the runner/server split ([runs and runners](../../docs/deep-dives/runs-and-runners.md)).
Code here may use the DB and storage; code on a GPU machine (runner, orchestrator, compute) may not, and
`tests/protops_runner/test_k8_boundaries.py` enforces that.

| Module | What it does |
|---|---|
| `page_writer.py` | `write_page`: one result page of a model into catalog rows (sequences, structures, scores) and structure files |
| `report.py` | `render_report`, `report_key`: the live HTML report of a run |
| `runner_service.py` | `RunnerService`: the server side of `protops_wire.RunnerPort`, one transaction per method (so far: setup and liveness, then `claim` (with the replay rule), `shard_state`, `close_shard`, `begin_hold` / `hold_status` / `end_hold`, the start calls `start_inputs` / `started` / `start_failed` / `restart_shard` / `mark_cancelled`, then `accept_page` (exactly-once result pages), `finish_shard`, `refresh_report`) |
| `local_port.py` | `LocalRunnerPort`: the same class used in-process as a port (tests, a no-API dev mode) |
| `convert.py` | ORM rows to the wire models |
| `routers/runner.py` | the runner's routes (`/api/v1/ping`, `/api/v1/runner/…`): each is one `RunnerService` method, reached with a run token; `install_error_handlers` maps `PortError`s to statuses |
| `routers/storage.py` | `PUT/GET/DELETE /api/v1/storage/…`: the only code that touches the store for runners; a run token may use only `runs/<RUN-n>/` of its own run |
| `routers/structures.py` | `GET /api/v1/structures?run=RUN-n&ids=STR-1,…` (list by run and/or id) and `GET /api/v1/structures/STR-n` (the file, named `STR-n.pdb\|cif`). Example: `curl -H "Authorization: Bearer $KEY" $API/api/v1/structures?run=RUN-5` |
| `amnesty.py` | `grant_amnesty`: at API start, runners that beat in the last 10 minutes count as alive now (an API restart must not make every runner look dead) |
| `views/logs.py` | `read_sources`, `merge`, `LogLine`: a run's runner and model logs read from storage and merged by time |
| `reads.py` | the API's answers to the CLI's read commands: `status_reply`, `result_reply`, `runs_text`, `runners_text` |
| `views/` | `format_status`, `format_results`, `format_runners`: the text of `run status`, `run result`, `runners list`, built next to the data they read. `run status` shows a `pinned:` line with the exact image once the run has one |
| `routers/runs.py` | the users' routes: `POST /runs` (submit), `GET /runs`, `/runs/{run}/status`, `/result`, `/logs`, `/shell-target`, `POST /runs/{run}/cancel`, `/start` (the API's launcher starts one runner), `/runner-token` (the one place a credential for a GPU machine is made), `GET /runners`, `POST /runners/{id}/stop`, `GET /snapshot`. None accepts a run token. An unknown run answers `no run RUN-99 (protops run list shows the runs)` |
| `submitting.py` | `submit_run`: writes a run the CLI resolved (it read the files and pinned the model); the same `submit()` as before. `model_warning`: with no registry it says the model is not on the machine that runs it yet and points to `scripts/build_model.sh` |
| `control.py` | `cancel_text`, `stop_runner_text`, `shell_target`: what `run cancel`, `runners stop` and `run shell` need, with the words the CLI prints |
| `prepping.py` | `prep_text`: `POST /runs/prep`, what bleaching would do to these inputs for the model metadata the CLI sent: resolved in a rolled-back savepoint with a throwaway storage overlay, nothing kept |
| `launch.py` | `start_runner`, `launch_status`: the API's launcher starts a runner container with a run token. A run that is already `succeeded` or `cancelled` is refused (`Conflict`, pointing to `protops run reproduce`); a `failed` run can be started again |
| `limits.py` | `BodyLimitMiddleware`: `PROTOPS_MAX_BODY_MB` (default 64) on `/api/v1/runner*` |
| `tokens.py` | per-run tokens: `mint`, `verify`, `refresh_if_due`, and the `run_scope` dependency the runner and storage routes use |

```bash
# its tests (the page writer needs a Postgres, see docs/development.md's testing section)
PYTHONPATH=src pipenv run pytest tests/protops_service -q
```
