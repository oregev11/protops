# protops_launchers: what starts a runner

A **launcher** puts a runner for a run on a machine. Laptop, lab box and
cloud differ only here: the runner itself is the same everywhere. The **API** picks one
(`PROTOPS_LAUNCHER`, default `local`; the CLI has no `--launcher` flag); its settings are env, never a table.
Nothing is started, and nothing costs money, until a user asks for a runner.

## Quickstart

```bash
protops runner start --run RUN-7                       # a runner container here for exactly that run
protops runner start --run RUN-7 --n-parallel 2        # 2 shards at once (a parent + 2 child runners)
protops login --url http://lab-1:8000                  # once; then the same command starts the runner on the lab box (its API starts it)
protops run submit … --start-runner [--n-parallel 2]   # submit, then start a runner for it
protops run wait RUN-7                                 # block until it ends (exit 1 unless it succeeded)
```

```python
from protops_launchers import start_runner
hid, launcher, ref = start_runner(session_factory, "RUN-7", ["--run", "RUN-7"])   # waits until it registers
```

## Public API

| Name | What it does |
|---|---|
| `Launcher` | the Protocol: `start(run_hid, runner_args, env) -> launch_ref`, `stop`, `logs`, `alive(launch_ref)`, `shell_command(container)` |
| `shell.resolve_shell_target(session, run, runner=False, shard_index=None)` | `protops run shell`: the run's live (or held, `--hold-on-failure`) shard → its host, launcher (+ ssh target on the lab box) and container (model or runner); says why when there is none |
| `get_launcher(name, **options)` / `launcher_names()` | the registry (`LAUNCHERS`: `local`, `ssh`); `skypilot` says which stage brings it; `target=` for `ssh` |
| `spotprice.get_spot_prices(infra).preview(accelerators)` / `format_preview` | read-only spot price + quota preview for `runner start --spot --dry-run` (AWS only; a `SpotPrices` per cloud, chosen by `PROTOPS_SKY_INFRA`) |
| `start_runner(...)` | the launcher starts a runner, then waits for it to register; on timeout, its last lines |
| `localhost_alias(url, alias)` | `localhost` → `host.docker.internal`, for URLs typed on the laptop and used inside a container |
| `local.LocalLauncher` | `docker run protops:latest runner --run RUN-n …` on this machine |
| `ssh.SshLauncher(target)` | the same container on the lab box, over ssh |
| `container.runner_container(...)` | the runner container, described once: `.sdk_kwargs()` for `local`, `.docker_argv()` for `ssh` |
| `images.push(name, to)` | `protops images push`: an image to a registry (tagged with the commit, returned by digest; for an ECR registry it first logs docker in itself with `ecr_login`: a boto3 token, falling back to your existing docker login if AWS says no) or over ssh (`docker save \| ssh … docker load`) |
| `images.runner_image()` | the runner image launchers start: `PROTOPS_IMAGE`, else `$PROTOPS_REGISTRY/protops:<sha>`, else `protops:latest` |

## The `local` launcher

```
 docker run -d protops:latest runner --run RUN-7 [--n-parallel K] …
   -v /var/run/docker.sock:/var/run/docker.sock   so it can start models next to itself
   --network protops                              its models join it, reached by name
   -e RUNNER_HOST=<this machine>                  all its runners share one host row → one set of GPU leases
   -e RUNNER_GPUS=… -e RUNNER_GPU_TYPE=…          detected here: inside its container there is no nvidia-smi
   --add-host host.docker.internal:host-gateway   PROTOPS_API_URL / --model-endpoint on localhost → the host
   (no storage mount against the API: files go through it); runs as your UID + the socket's group
   labels protops.role=runner, protops.run=RUN-7
```

- It passes the API's address, a token for this run and `RUNNER_*` / `PROTOPS_USER`, and **no DB or storage setting**: without `PROTOPS_API_URL` it refuses to start anything.
- The image is `$PROTOPS_IMAGE`, default `protops:latest` (what `docker compose build` tags).
- Finished runner containers are kept, so `logs()` can show why one never came up (a wrong GPU,
  no free GPU, an unreachable DB). The next `start` removes them.
- Inside the compose stack instead: `docker compose --profile runner run --rm runner --run RUN-7`.

## The `ssh` launcher (the lab box)

```
 an API with PROTOPS_LAUNCHER=ssh PROTOPS_SSH_TARGET=alice@lab-1 (on a machine with an ssh client), asked: protops runner start --run RUN-8 --n-parallel 2
   ──ssh──► lab-1: hostname · nvidia-smi · id · the Docker socket's group · ~/.protops.env?   (one probe)
   ──ssh──► lab-1: docker run -d --env-file /dev/stdin … protops:latest runner --run RUN-8 --n-parallel 2   (the run token on stdin)
```

- **The same container** as `local` (`container.runner_container`), started by the docker CLI on the box.
- Against the API there is nothing to share: the box's runner writes files through the API, and your laptop reads
  them back through it (`run result`, `run logs`). (The old DB way needed the same DB and storage on both sides.)
- **GPUs are optional.** A CPU-only box works: no `nvidia-smi` means no GPUs (`RUNNER_GPUS=none`), and
  a run without `--gpu` needs none, nor the NVIDIA toolkit. A GPU run on such a box is refused, saying
  how many GPUs it needs and how many the box has.
- **Settings come from the box**: `--env-file ~/.protops.env` there (`PROTOPS_SSH_ENV_FILE`). Against the API it holds
  only `PROTOPS_API_URL` (as the box reaches the API) and optional `RUNNER_*`; the run token arrives on ssh's stdin
  (`--env-file /dev/stdin`), in no command line. (The old way: `DATABASE_URL` and `STORAGE_*` there.)
- **The machine is the box**: `RUNNER_HOST` = its hostname, `RUNNER_GPUS`/`RUNNER_GPU_TYPE` from its
  `nvidia-smi` (the env file may set them; it wins), so every user's runners there share its GPU leases.
- **Launch ref** `user@host:container`; `stop`/`logs`/`alive` go over ssh. `--ssh` or
  `PROTOPS_SSH_TARGET`; extra ssh flags in `PROTOPS_SSH_OPTIONS` (`-p 2222 -i ~/.ssh/lab -J gateway`).
  Your own keys/agent; `BatchMode`, so it never prompts.
- **Refusals that say what to do**: no env file on the box, no runner image there
  (`docker save protops:latest | ssh lab-1 docker load`; `protops images push`), ssh itself failing.
- The runner checks at start that the box reaches the DB and storage (`check_reachable`), and
  refuses with the host:port it tried (never the password).

## Images: getting them where runners run

```bash
export PROTOPS_REGISTRY=ghcr.io/you                 # once; `docker login ghcr.io` is docker's business
protops images push runner                          # → ghcr.io/you/protops:<sha>; launchers now start it
protops images push esm-if                          # → ghcr.io/you/protops-model-esm-if@sha256:…  (submit with it)
protops images push esm-if --to ssh:alice@lab-1      # no registry: docker save | ssh alice@lab-1 docker load
```

- Tags are the commit (12 chars); a checkout with uncommitted changes is refused.
- **Pinning:** `submit` pins a model to the digest a registry serves when it has one (any machine
  can pull it), else to this machine's image (only machines that have it can run it).
- **Missing images say what to do**, on either launcher: a local-only image built elsewhere →
  "Ship it: protops images push … --to ssh:…"; a registry tag that isn't there → "protops images push …".

## The `fakecloud` launcher (test-only)

A cloud, pretended, on this machine's Docker: `--n-parallel K` becomes K independent runner containers (no parent), each its
own host (`fakecloud-<job>-<rank>`), like K rented VMs. `reclaim(ref, rank)` kills one without a drain and starts a
replacement on a new host: a spot loss, at $0. It is **not** in `LAUNCHERS` (users never see it); tests register it.
`tests/protops_launchers/test_contract.py` runs one suite against every launcher: a new one adds a case and gets it all.

## The `skypilot` launcher (the cloud — provisional until the live spike)

```
 API (PROTOPS_LAUNCHER=skypilot, PROTOPS_RUNNER_API_URL=https://<public api>)
   └─ SkyPilot managed job, num_nodes=K ─► K GPU VMs, each:  docker login ECR → docker run protops runner --run RUN-9
                                           knows only PROTOPS_API_URL + its run token (a SkyPilot secret, handed over on stdin)
```
No DB, storage or SSM setting reaches a VM. The API address must be public: a `localhost`/`host.docker.internal`
address is refused before anything is rented. Install SkyPilot where the API runs: `pip install "skypilot[aws]"` (an optional
extra; only `skyclient.py` imports `sky`). API env: `PROTOPS_SKY_INFRA`, `PROTOPS_SKY_SPOT`, `PROTOPS_SKY_ANY_GPU`,
`PROTOPS_SKY_START_TIMEOUT` (30m), `PROTOPS_SKY_USD_PER_HOUR`, `PROTOPS_REGISTRY`, `AWS_REGION`. A start that never registers
is stopped by the CLI (`DELETE /runs/{id}/launch`), so no VM is left billing. Tested against a fake `SkyClient` only.

**VM boot and the AWS CLI.** SkyPilot's image has Docker but no AWS CLI, so each VM installs it (`apt-get install awscli`) before
the ECR login. VMs that boot together all ask the regional Ubuntu mirror at once and it answers some with HTTP 503, which used to end the
job (4 of 6 runners in the hub burst test). The install is now tried up to **10 times** (`APT_TRIES`, with `Acquire::Retries=5`
and a growing, jittered pause, about 4 minutes in all), then fails with `apt could not install awscli after 10 tries`. An image that
already has `aws` skips the step. Code: `INSTALL_AWS_CLI` in `skypilot.py`; tests run that bash with a `sudo` that fails on purpose.

**Debugging:** `protops run shell RUN-9 --shard 2` finds the node from the shard's runner (`job/rank`) and goes
`ssh -t ubuntu@<node> docker exec -it …` (`PROTOPS_SKY_SSH_USER`, `PROTOPS_SKY_SSH_KEY`, default `~/.ssh/sky-key`).
`--hold-on-failure 15m` works as on the lab box but is **cut to `--max-lifetime`**: a held model keeps a paid VM alive.
When the hold ends the runner exits and SkyPilot ends the VM. *(The ssh path is unverified.)*

A run with **no `--gpu`** rents a plain CPU VM (`JobSpec.accelerators=None`) of at least `PROTOPS_SKY_CPUS` (default `4+`) vCPUs and
`PROTOPS_SKY_MEMORY` (default `8+`) GB, not SkyPilot's larger default; a GPU run leaves the size to its GPU.

### Spot: waiting for capacity, with a deadline

`runner start --run RUN-9 --spot --spot-wait 12h` starts on spot when AWS has capacity; `--dry-run` first shows the price.

```
 --spot alone      SkyPilot retries the launch for ever; the CLI stops waiting after PROTOPS_SKY_START_TIMEOUT (30m) and cancels the job
 --spot-wait 12h   API: runs.spot_wait_until = now+12h, runner gets --start-by, the CLI waits as long
                   capacity ─► VM ─► runner registers ─► runs.spot_wait_until cleared
                   no capacity by the deadline ─► the next request touching the run (status, /launch, start) cancels the job
```
Waiting rents no GPU but keeps SkyPilot's controller VM (~$0.08/h) up: the deadline bounds that. `--spot-wait` needs `--spot` and a renting
launcher (409 otherwise); it is the API's (`protops_service.launch.cancel_overdue_spot_wait`) and the runner ignores it, but the runner honours
`--start-by` (`protops_runner.runner.check_start_by`). Without capacity or with a spot quota of 0 a start waits, it does not fail: see
[setup.md C.0.e](../../docs/setup.md#c0e-spot-gpus-what-they-cost-how-to-wait-for-one-and-the-deadline). Tested with fakes only.

## Cost guards

A launcher with `rents_machines = True` (`skypilot`, test-only `fakecloud`) is held to the guards in
`protops_service/guards.py` when the API starts a runner; `local` and `ssh` never are. API env:
`PROTOPS_MAX_NODES` (default 4), `PROTOPS_MONTHLY_BUDGET_USD` (unset = unchecked), `PROTOPS_MAX_LIFETIME` (default 6h).
A refusal is HTTP 409 and rents nothing; every rented runner gets `--max-lifetime` and exits `max_lifetime` after it.

## Starting many runners at once: the concurrency limit

**Why.** On a cloud launcher, `POST /runs/{id}/start` does not answer until SkyPilot has accepted the job: minutes the first time. For that
whole time the start holds an API thread, a database connection and a SkyPilot process. A burst of starts (7 at once was enough on a
`t3.medium`) used them all up: "can't start new thread", pool timeouts, a hub that had to be rebooted.

**What.** The API lets only `PROTOPS_MAX_CONCURRENT_STARTS` starts run at once (default **3**; Terraform `max_concurrent_starts`). A start
over the limit is *refused, not queued* (a waiting request would hold the very thread the limit protects): HTTP **429 Too Many Requests**
with `Retry-After: 30`, and nothing is rented. The CLI reads `Retry-After`, prints a line, and asks again.

```
CLI x7 --POST /start--> API --+--> slot 1 --> launcher.start (SkyPilot) ...
                              +--> slot 2 --> launcher.start
                              +--> slot 3 --> launcher.start
                              +--> no slot --> 429 + Retry-After: 30   (nothing rented)
          ^                                          |
          +------ waits 30 s, asks again (up to 15 min, then a clear error) <---+
```

What you see when the hub is busy (`protops run submit … --start-runner`, or `protops runner start`):

```
RUN-165: the hub is already starting its limit of runners, waiting 30s for a free slot
```

After 15 minutes of that the CLI stops with `the API … stayed busy for 15 min (too many runner starts at once …): try again later or
start fewer at a time`. The limit counts starts *in flight* (the `launcher.start` call), not runs that are already up.

**Scope.** Only launchers that rent machines (`skypilot`, test-only `fakecloud`); `local` and `ssh` are never limited. The count is per API
process (the hub runs one uvicorn process) and resets when the API restarts. Code: `StartSlots` in `protops_service/guards.py`, applied in
`protops_service/launch.py`; the retry is `_post_start` in `protops_launchers/api.py`.

**Changing it.** On a hub: `max_concurrent_starts` in `infra/aws/terraform.tfvars`, then `apply.sh`. Raise it only with a bigger API host
(`api_instance_type`); 3 is a conservative guess for a `t3.medium` (measuring the real number is still open).

**Known limits.** The limit protects the API, not the VMs: once SkyPilot has accepted the starts, the VMs boot in parallel. A burst used to
fail on the VM's `apt-get install awscli` (mirror 503); that step now retries (see the skypilot section). Waiting clients also poll
`/launch`, which asks SkyPilot each time. The real number of starts a hub can take at once is not measured yet.

**Check it** (`scripts/validate/`; the first needs a disposable Postgres in `DATABASE_URL`, the second a deployed hub and costs a few cents):

```bash
DATABASE_URL=postgresql+psycopg2://… PYTHONPATH=src pipenv run python scripts/validate/start_throttle_local.py     # 8 starts, cap 3: peak 3
scripts/validate/start_throttle_hub.sh --env protops_aws.env                                                     # 6 mock runs at once
```

## Adding a launcher

1. Implement `start` / `stop` / `logs` / `alive` / `shell_command` in `protops_launchers/<name>.py`; its settings are flags + env.
2. Register it in `base.LAUNCHERS`.

No caller changes: `runner start`, `submit --start-runner` and the runner are the same for every launcher.

## Tests

```bash
PYTHONPATH=src pipenv run pytest tests/protops_launchers -q
PYTHONPATH=src pipenv run pytest tests/protops_launchers/test_ssh_sshd.py -q   # the ssh launcher against a real sshd (Docker, ~1 min)
```
