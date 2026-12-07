# scripts/: what each script does

Everything here is a plain bash (or Python) script you run **from the repo root**. All of them are verbose by default (each step goes to stderr;
`VERBOSE=1` also traces every command), and most take `--help`. The ones that spend money say so in their first lines.

```
 start & build            cloud admin               lab box
 ─────────────            ───────────               ───────
 up.sh                    cloud/apply.sh            lab/smoke.sh
 build_model.sh           cloud/restart_api.sh      lab/ec2_labbox.sh
 build_base.sh            cloud/env.sh
 smoke_model.sh           cloud/destroy.sh
 new_model.py             …
```

## Start and build (everyday)

| Script | What it does | Cost / touches |
|---|---|---|
| `up.sh [--lab] [--gpus 0,1] [--database-url URL]` (also `protops up`, same flags) | Starts protops on **this** machine: writes `.env` once (never overwrites), builds the API image, starts Postgres and the API, creates the tables. `--database-url` uses a Postgres you already run instead of the container ([setup B.1b](../docs/setup.md#b1b-optional-use-a-database-you-already-run-remote-postgres)). `--lab` also makes an API key for a lab box and prints the `protops login` line for your users. | free; Docker on this machine |
| `build_model.sh <model>` (also `protops build <model>`) | Builds one model image from `models/<model>/` as `protops-model-<model>:<commit>` and `:latest`. | free; local Docker |
| `release.sh vX.Y.Z [--dry-run] [--skip-ci-check]` | Checks main, a clean tree and green CI, then tags and pushes `vX.Y.Z`; the tag publishes the platform image to GHCR (`.github/workflows/release.yml`). | free; the push needs repo rights |
| `build_base.sh <name>` | Builds a shared base image from `docker/<name>.Dockerfile` (heavy dependencies like PyTorch); model images build `FROM` it. | free; local Docker, large |
| `smoke_model.sh <model> [port] [task]` | Runs a built model image and walks its 4-endpoint contract (`/health`, `/metadata`, `/run`, `/results`), then prints what it returned. | free; local Docker |
| `new_model.py` | Scaffolds a new model wrapper: `models/<name>/` plus a test stub. See the [model-wrapper guide](../models/README.md). | writes files |

## Cloud (AWS), for the admin who creates the hub ([setup part C](../docs/setup.md#c-cloud-setup-aws))

All take `--region` (or `AWS_REGION`); the region is never guessed. `DRY_RUN=1` prints what a script would do and calls nothing.

| Script | What it does | Cost / touches |
|---|---|---|
| `cloud/bootstrap.sh aws` | Once per account+region: the S3 bucket that holds Terraform's state, and `infra/aws/backend.hcl`. | cents a month |
| `cloud/apply.sh aws` (or `protops up --aws`) | Creates the hub: state bucket, `terraform apply`, writes `protops_aws.env`, pushes the runner image, then offers `protops login`. | **≈ $45/month while the hub exists** |
| `cloud/env.sh aws` | Rewrites `protops_aws.env` from Terraform's outputs (a new teammate, or after a re-apply). | free, read-only |
| `cloud/restart_api.sh aws --env protops_aws.env` | Ships a new image to the running API host and restarts the API, without replacing the host. | cents; restarts the API |
| `cloud/allow-my-ip.sh` | Lets this machine's IP reach the hub's database and the GPU VMs' ssh. | free |
| `cloud/host.sh '<command>'` | Runs one shell command **on** the API host over SSM, to look inside (`docker logs`, `sky jobs queue`). | free unless your command changes something |
| `cloud/s3.sh [ls\|du\|get] [PATH]` | Looks inside the hub's S3 bucket (finds it by itself; `protops whoami` prints it as `storage:`). Read-only. | free |
| `cloud/smoke.sh aws --env protops_aws.env` | The cloud end to end: a tiny mock run on 2 spot GPU VMs, one reclaimed mid-run. Written but never run against AWS. | **rents GPU VMs** (≈ $0.15) |
| `cloud/destroy.sh aws` (or `protops infra destroy aws`) | Removes the hub (database and bucket contents included, a final DB snapshot is kept) and looks for anything still billing. | destroys data |
| `cloud/lib.sh` | Shared helpers of the scripts above (not run on its own). | |

## Lab box ([setup part B](../docs/setup.md#b-lab-box-setup))

| Script | What it does | Cost / touches |
|---|---|---|
| `lab/smoke.sh --env FILE --ssh USER@HOST` | On a **real** lab box: submits 8 items to its API, 2 runners at once, and checks every item is written once and no two models share a GPU. | uses the box's GPUs |
| `lab/ec2_labbox.sh up\|sync\|status\|stop\|start\|ssh\|destroy` | A long-lived EC2 instance to serve as a lab box (optional, setup B.0); `up` also copies the repo onto it. [Details](lab/README.md). | **bills while it exists** (a stopped box keeps its disk) |

`INSTANCE_TYPE=t3.large MAX_HOURS=3 lab/ec2_labbox.sh up` makes a cheap throwaway CPU box that terminates itself.
| `lab/api_sql.py` | One read-only SQL statement through the API's SQL console, for scripts that hold no `DATABASE_URL`. | read-only |


## Helpers

`lib.sh` is sourced by every script: `step`, `log`, `fail`, `wait_for`, and `take_env_flag` / `load_hub_env` (the `--env FILE` rule: a script that touches a
hub names it, clears the terminal's `PROTOPS_API_*` and `AWS_REGION`, and loads only that file).
