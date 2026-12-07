# infra/aws: the cloud hub (Terraform)

The cloud hub. Everything a cloud run shares: the **network**, **IAM**, **the bucket**,
**the DB**, **the API host**, then ECR + SSM + a budget alarm. The GPU VMs themselves are **not** here:
SkyPilot rents them per run (the API's `skypilot` launcher) inside this network. `terraform destroy` leaves nothing.

**The rule:** no GPU machine holds database or storage credentials. The API host is the only client of the DB and the bucket; a rented VM
knows the API's address and a run token, nothing else.

```mermaid
flowchart LR
    %% INPUT
    CLI["👤 protops CLI<br/>(API key)"]

    %% APPLICATION
    subgraph VPC["VPC 10.42.0.0/16 · 2 public subnets · no NAT"]
        API["🌐 API host (EC2 + Caddy TLS)<br/>sg: api_host"]
        VM["⚙️ GPU VM (SkyPilot)<br/>sg: gpu_vm · role: ECR pull only"]
    end

    %% DATA
    DB[("🗄️ RDS Postgres<br/>sg: db")]
    S3[("📦 S3 bucket")]

    %% EXTERNAL
    ECR["☁️ ECR · SSM"]

    %% FLOW
    CLI -- "443" --> API
    VM -- "443 + run token" --> API
    API -- "5432" --> DB
    API --> S3
    API -- "rents VMs" --> VM
    API -- "settings" --> ECR
    VM -- "pull image" --> ECR

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class API,VM app
    class DB,S3 data
    class ECR external
    class CLI client
```

## What it creates ($0 to keep: nothing here is applied while developing)

| File | Creates |
|---|---|
| `networking.tf` | VPC, internet gateway, 2 public subnets, route table; security groups `api_host` (443/80 from anywhere: the one opening), `gpu_vm` (egress all, ssh from `allowed_cidrs`), `db` (5432 from `api_host`, and `allowed_cidrs` if set) |
| `iam.tf` | roles: `gpu-vm` (ECR pull only), `api-host` (SSM settings, the bucket, ECR, start/stop VMs, pass only the VM role); group `image-pushers` (ECR push) |
| `apihost.tf` + `apihost_user_data.sh.tftpl` | one `t3.medium` (≈ $30/month; a `t3.small` runs out of memory once SkyPilot launches a job) + Elastic IP; boot: Docker, settings from SSM, `migrate`, `serve`, Caddy (TLS for `api_domain`). Needs `api_domain` |
| `storage.tf` | the private S3 bucket `protops-storage-<account>`: public access blocked, ACLs off, AES256, TLS only |
| `database.tf` | RDS Postgres 16 `db.t4g.micro` (encrypted, TLS required, 7-day backups; private unless `allowed_cidrs`) and `/protops/DATABASE_URL`; **created last** (it `depends_on` the other independent resources, so an error elsewhere stops the apply before a database exists) |
| `settings.tf` | SSM `/protops/*` the API reads: token secret, API key, `STORAGE_*`, `PROTOPS_LAUNCHER=skypilot`, `PROTOPS_RUNNER_API_URL`, the cost guards |
| `registry.tf` | ECR repositories (`protops`, `protops-model-*`; last 20 images kept) |
| `budget.tf` | the AWS Budgets email alarm (only with `budget_email`): the outside safety net behind protops' own cost guards |
| `variables.tf`, `versions.tf`, `outputs.tf` | knobs; Terraform >= 1.10 + S3 backend (partial) + default tag `project=protops`; `api_url`, `api_key`, `registry`, … |

No NAT gateway on purpose (about $32/month).

## Use it (written, **never run against a real account**)

```bash
[API_DOMAIN=api.you.org] BUDGET_EMAIL=you@example.com scripts/cloud/apply.sh aws --region us-east-2   # state bucket → plan → apply → protops_aws.env → push images   (≈ $30/month while it exists)
#   then create the DNS A record  protops.example.org → output api_host_ip  (apply.sh prints it)
set -a; source protops_aws.env; set +a                  # PROTOPS_API_URL + PROTOPS_API_KEY + PROTOPS_REGISTRY: the CLI now talks to the cloud hub
scripts/cloud/smoke.sh aws --env protops_aws.env                          # a tiny mock run on 2 spot GPU VMs, one reclaimed mid-run, every score once   (≈ cents)
scripts/cloud/destroy.sh aws --region us-east-2 [--state]              # cancel jobs, empty the bucket, destroy, then check nothing tagged protops is left
```
Every script is verbose and takes `DRY_RUN=1` (tested: a dry run reaches nothing). Set `budget_email` **before** renting GPUs.

## IAM: least privilege

| Identity | Can | Cannot |
|---|---|---|
| **GPU VM role** | pull `protops*` images, ECR login | read SSM, touch S3, anything on EC2 or IAM: a leaked VM credential reaches the API only with its run token |
| **API host role** | read `/protops/*` (+ decrypt via SSM only), use the bucket, pull images, describe/start/stop VMs in the region, **pass only the VM role** | any other role or service |
| **image-pushers group** | push `protops*` images | everything else: laptops reach data only through the API |

> **Answered live:** SkyPilot's *jobs controller* is a VM that launches the GPU VMs, so it has its own role (`sky_controller`:
> the EC2 launch statements shared with the API host, PassRole of the GPU VM role only). The `serve` image carries `skypilot[aws]==0.14.1`,
> and the API writes SkyPilot's config from the `PROTOPS_SKY_*` settings (`protops_launchers/skyconfig.py`). The controller is deleted after 10 idle
> minutes. `tests/infra` still refuses service-wide IAM wildcards: widen the policy only from a measured `AccessDenied`.

## Checks that cost nothing (no AWS account)

```bash
terraform -chdir=infra/aws fmt -check -recursive
terraform -chdir=infra/aws init -backend=false && terraform -chdir=infra/aws validate
pipenv run pytest tests/infra -q            # the same, plus: only the API's https is open to the world, everything tagged, scripts are valid bash
```
`plan` / `apply` have not been run by anyone: they need an AWS account and create billable resources.
