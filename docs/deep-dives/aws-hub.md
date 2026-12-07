# Deep dive: the AWS hub

**[protops](../../README.md)** › **[Docs](../README.md)** › The AWS hub

### AWS architecture: the cloud hub in detail

Written from `infra/aws/*.tf`, `infra/aws/apihost_user_data.sh.tftpl` and `scripts/cloud/*`. **Applied to a real
account** (a mock-model run completed on a rented T4); the spot, multi-VM and real-model paths are still unverified. Step-by-step setup: [setup.md, part C](../setup.md#c-cloud-setup-aws).*

The strength of protops is that you can **scale up without rewriting anything**: a run you tried on your laptop moves to
a shared GPU server or to rented cloud GPUs (AWS first) by changing where `PROTOPS_API_URL` points. This is the part that
makes the third setup possible.

The cloud hub is **one always-on EC2 machine (the API host) plus managed services**. GPU machines are not part of it:
[SkyPilot](https://docs.skypilot.co/en/latest/) rents them for a run and removes them after. Everything *standing* is created by Terraform in one VPC in one
region. **Two tools, two jobs:**

```mermaid
flowchart LR
    %% INPUT
    Admin["Admin (once)<br/>scripts/cloud/apply.sh"]
    User["You (every run)<br/>protops run submit / runner start"]

    %% TERRAFORM: the standing infrastructure
    subgraph TF["TERRAFORM builds and owns the standing infrastructure (non-model)"]
        direction TB
        Net["VPC · subnets · security groups"]
        Host["API host<br/>EC2 + Elastic IP + Caddy (TLS)"]
        Data[("RDS Postgres + S3 bucket")]
        Cfg["SSM settings · IAM roles<br/>ECR repos · budget alarm"]
    end

    %% SKYPILOT: the per-run machines
    subgraph SKY["SKYPILOT rents and removes the GPU machines, per run"]
        direction TB
        Rent["SkyPilot<br/>(called by the API)"]
        VMs["GPU VMs: runner + model<br/>exist only while a run goes"]
    end

    %% FLOW
    Admin -->|"terraform apply (once)"| TF
    User -->|"HTTPS + API key"| Host
    Host --> Data
    Host -->|"runner start: asks SkyPilot for K VMs"| Rent
    Rent -->|"launches / terminates (EC2)"| VMs
    VMs -->|"HTTPS + run token"| Host
    Cfg -.->|"settings, images, permissions"| Host
    Cfg -.->|"images, permissions"| VMs

    classDef tf fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef sky fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class Net,Host,Cfg tf
    class Rent,VMs sky
    class Data data
    class Admin,User client
```

- **Terraform** builds and owns the **non-model infrastructure**: network, API host and TLS, database, bucket, settings,
  permissions, image repositories. Run once by `scripts/cloud/apply.sh`; it keeps a *state* so it can plan changes and
  remove everything (`destroy.sh`). About $45/month while it exists.
- **SkyPilot**, called by the API on `runner start`, manages the **GPU VMs**: it launches them with the runner and
  terminates them when the run ends or `--max-lifetime` passes. Terraform never creates a GPU VM, and SkyPilot never
  touches the standing infrastructure. You pay for the VMs only while they exist.

The same picture, in more detail:

```mermaid
flowchart LR
    %% INPUT
    User["You<br/>protops CLI<br/>(API key)"]
    DNS["Your DNS<br/>api.example.org → Elastic IP"]

    %% APPLICATION
    subgraph VPC["VPC 10.42.0.0/16 · 2 public subnets (2 AZs) · internet gateway · no NAT"]
        subgraph APIH["API host · EC2 t3.medium · Elastic IP"]
            Caddy["Caddy<br/>TLS :443 / :80"]
            API["protops API<br/>127.0.0.1:8000 only"]
        end
        VM["GPU VMs (SkyPilot)<br/>runner + run token<br/>only while a run goes"]
        DB[("RDS Postgres 16<br/>private, TLS required")]
    end

    %% DATA (S3 is a regional service, outside the VPC)
    S3[("S3 bucket<br/>private, encrypted")]

    %% EXTERNAL
    SSM["SSM Parameter Store<br/>/protops/* (SecureString)"]
    ECR["ECR<br/>protops images"]
    LE["Let's Encrypt"]

    %% FLOW
    User -->|"HTTPS 443"| Caddy
    DNS -.->|"resolves to"| Caddy
    Caddy -->|"localhost"| API
    Caddy <-->|"certificate (ACME)"| LE
    VM -->|"HTTPS 443 + run token"| Caddy
    API -->|"5432 (only this host)"| DB
    API --> S3
    API -->|"rents / stops (EC2 API)"| VM
    SSM -.->|"read once at boot"| API
    ECR -.->|"image pull"| API
    ECR -.->|"image pull"| VM

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class Caddy,API,VM app
    class DB,S3 data
    class SSM,ECR,LE,DNS external
    class User client
```

#### The pieces, one by one

| Piece | What it is | Terraform file | Why it is this way |
|---|---|---|---|
| **VPC** | `10.42.0.0/16`, two public subnets in two availability zones, an internet gateway | `networking.tf` | RDS needs a subnet group over ≥ 2 zones. **No NAT gateway** on purpose (≈ $32/month): every instance has a public IP and reaches the internet directly. |
| **API host** | one `t3.medium` (Amazon Linux 2023, 20 GB encrypted disk, IMDSv2 only) with an **Elastic IP** | `apihost.tf`, `apihost_user_data.sh.tftpl` | The API is the only client of the database and the storage (no GPU machine ever holds their credentials), and rented GPU VMs have to reach it from the internet, so it needs a stable public address. |
| **RDS Postgres** | Postgres 16, `db.t4g.micro`, 20 GB, encrypted, 7-day backups, single AZ | `database.tf` | `rds.force_ssl` is on and the URL says `sslmode=require`. It is **private** (no public address) unless you set `allowed_cidrs` for an admin. A final snapshot `protops-final` survives `destroy`. |
| **S3 bucket** | `protops-storage-<account>` | `storage.tf` | Public access blocked, ACLs off, AES256, and a bucket policy that refuses non-TLS requests. |
| **ECR** | repositories `protops`, `protops-model-*` (last 20 images kept) | `registry.tf` | Both the API host and the GPU VMs pull images from here, and a VM's role allows nothing else (see IAM below). |
| **SSM Parameter Store** | every `/protops/*` setting as a SecureString | `settings.tf`, `database.tf` | The one channel for configuration: no secret is in the boot script, the AMI, or the image. |
| **IAM** | a `gpu-vm` role, an `api-host` role, an `image-pushers` group | `iam.tf` | Least privilege, see the table below. |
| **Budget alarm** | an AWS Budgets email at 80 % actual and 100 % forecast | `budget.tf` | The outside safety net: it does not depend on protops' own spend estimate being right. Needs `budget_email`. |
| **GPU VMs** | **not in Terraform.** SkyPilot launches them into this VPC with the `gpu_vm` security group and role | (`protops_launchers/skypilot.py`) | They cost money only between `runner start` and the end of the run, and Terraform has nothing to remember about them. |

#### Who may talk to whom (security groups)

| From → to | Port | Allowed? | Why |
|---|---|---|---|
| Internet → API host | 443 | **yes, from anywhere** | The one deliberate opening: your laptop and rented VMs (changing addresses) call the API here. They are authenticated by the API key and by run tokens. |
| Internet → API host | 80 | yes | Only for Caddy's certificate challenge and the redirect to HTTPS. |
| Internet → API host | 22 | **no** | No ssh to the API host. |
| API host → DB | 5432 | yes (this security group only) | The API is the only DB client. GPU VMs cannot reach the DB at all. |
| Admin IPs (`allowed_cidrs`) → DB, → GPU VM | 5432, 22 | only if you set `allowed_cidrs` | `psql` for an admin, and `run shell` on a VM. `scripts/cloud/allow-my-ip.sh` sets it. |
| GPU VM → anywhere | outbound | yes | To reach the API, ECR and package mirrors. Inbound is closed except the admin ssh above. |

| Identity | Can | Cannot |
|---|---|---|
| **`gpu-vm` role** | pull `protops*` images | read SSM, touch S3, call EC2 or IAM. A leaked VM credential reaches the API only together with its run token. |
| **`api-host` role** | read `/protops/*`, use the bucket, pull images, describe/start/stop VMs in the region, **pass only the `gpu-vm` role** to a new VM | any other role or service |
| **`image-pushers` group** | push `protops*` images | everything else (laptops read data only through the API) |

#### TLS and Caddy: how `https://api.example.org` works

**TLS** encrypts the traffic between a client and the API and proves the client reached the right server (the address
in the certificate). Without it, the API key and the run tokens would cross the internet in clear text. A certificate
has to come from a trusted authority (here **Let's Encrypt**, free) and expires after about 90 days.

**Caddy** is a small web server that does all of that by itself ("automatic HTTPS"). The API host runs it as a Docker
container with one command (from the boot script):

```bash
# what the host runs: TLS for the name, forwarding to the API
caddy reverse-proxy --from api.example.org --to 127.0.0.1:8000
```

That one line means: *listen for the name `api.example.org` on 443 and 80, get a certificate for it, and pass every
request to the API on `127.0.0.1:8000`.* What happens, in order:

```mermaid
sequenceDiagram
    autonumber
    participant Op as You (once)
    participant DNS as Your DNS
    participant C as Caddy (API host)
    participant LE as Let's Encrypt
    participant A as protops API :8000
    participant Cl as Laptop / GPU VM

    Op->>DNS: create A record api.example.org → Elastic IP
    Note over C: boot: container starts with --from api.example.org
    C->>LE: order a certificate for api.example.org
    LE->>C: challenge on port 80 (or 443) at that name
    C-->>LE: answer (this proves the name points at this host)
    LE-->>C: certificate (renewed automatically before it expires)
    Cl->>C: HTTPS request + API key or run token
    C->>A: plain HTTP on 127.0.0.1:8000
    A-->>Cl: response, through Caddy
```

- **Why port 80 is open:** Let's Encrypt must be able to reach the host to check the name, and Caddy redirects any plain-HTTP request to HTTPS.
- **Why the API listens only on `127.0.0.1:8000`:** it speaks plain HTTP, so nothing but Caddy on the same machine may reach it. There is no way to talk to the API without going through TLS.
- **The DNS record is yours**, not Terraform's (`apply.sh` prints the Elastic IP to point it at). Until the name resolves to the host, Caddy cannot get a certificate and the API is unreachable; it keeps retrying. No domain? See the next section.
- **Why `network host`:** Caddy shares the host's network so it can bind 80 and 443 directly and reach `127.0.0.1:8000`.
- **Not covered by the code today:** the certificate lives inside the Caddy container (no volume is mounted). A container *restart* keeps it; re-creating the container or replacing the host asks Let's Encrypt for a new one, which is rate-limited. See the gaps list below.

#### Which name? IP, DNS and the domain you may not have

An **IP address** (`203.0.113.10`) is how computers find each other; a **name** (`api.example.org`) is how people do,
and **DNS** is the phone book between them (an **A record** = "this name → this IP"). The cloud API host has a fixed
public IP (an AWS Elastic IP), but protops needs a *name* for it, because HTTPS needs a certificate and **Let's Encrypt
only issues certificates for names, never for a bare IP**. It proves a name by looking it up, going to the IP it finds
and asking the server there to answer a challenge (the sequence above).

```mermaid
flowchart LR
    %% INPUT
    Dom["API_DOMAIN<br/>the name you choose"]

    %% EXTERNAL
    DNS["DNS A record<br/>name → Elastic IP"]
    LE["Let's Encrypt"]

    %% APPLICATION
    subgraph AWS["Your AWS account"]
        EIP["Elastic IP<br/>203.0.113.10"]
        Caddy["Caddy on the API host"]
    end
    Users["Laptops + GPU VMs<br/>https://API_DOMAIN"]

    %% FLOW
    Dom --> DNS
    DNS -->|resolves to| EIP
    EIP --> Caddy
    Caddy -->|orders a certificate for the name| LE
    LE -->|challenge goes to the name's IP| Caddy
    Users -->|look the name up, then connect| DNS

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class EIP,Caddy app
    class DNS,LE external
    class Dom,Users client
```

You do **not** need to buy a domain:

| Option | Cost | Notes |
|---|---|---|
| `sslip.io` | free | `203-0-113-10.sslip.io` resolves to `203.0.113.10` by itself; no record to create. Good for a trial. |
| A free DNS name (DuckDNS …) | free | You register it and point it at the IP. |
| A domain you buy | ≈ $3–15 / year | The stable choice for a hub you keep. |
| The bare IP | n/a | Not possible: no certificate for an IP, and `apply.sh` requires `API_DOMAIN`. |

**How it works with no domain:** leave `API_DOMAIN` unset. Terraform creates the Elastic IP as its own resource before
the host, builds `<ip-with-dashes>.sslip.io` from it inside the same apply and hands that name to Caddy and to the API's
settings, so there is nothing to look up in advance.

**The catch:** the Elastic IP belongs to the hub. After `destroy.sh` and a new `apply.sh` the IP changes, so a name built
from the IP changes with it (a name you own only needs its A record updated). Step by step: [setup.md, C.8](../setup.md#c8-the-address-of-the-api-optional).

#### Terraform: how the infrastructure is described

Terraform reads the `.tf` files in `infra/aws/`, compares them with what exists (its **state**), and makes the difference
real. Every resource is code, so `plan` shows a change before it happens and `destroy` removes it all.

```mermaid
flowchart LR
    %% INPUT
    Admin["Admin laptop<br/>AWS credentials"]
    Vars["Your inputs<br/>API_DOMAIN, BUDGET_EMAIL,<br/>region, max_nodes ..."]

    %% APPLICATION
    subgraph Scripts["scripts/cloud (wrap Terraform)"]
        Boot["bootstrap.sh<br/>(once)"]
        Apply["apply.sh<br/>plan → ask → apply"]
        Env["env.sh"]
        Destroy["destroy.sh"]
    end
    TF["Terraform<br/>infra/aws/*.tf"]

    %% DATA
    State[("S3: protops-tfstate-account-region<br/>versioned, encrypted, private<br/>(Terraform's memory)")]
    Hub["The hub in AWS<br/>VPC · API host · RDS · S3 · ECR · SSM · IAM · budget"]
    EnvFile["protops_aws.env<br/>API URL + key + registry<br/>(git-ignored, mode 600)"]

    %% FLOW
    Admin --> Boot --> State
    Admin --> Apply
    Vars --> Apply --> TF
    TF <-->|"state + lock file"| State
    TF -->|"creates / changes / destroys"| Hub
    Apply --> Env
    Env -->|"terraform output"| EnvFile
    Destroy --> TF

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class Boot,Apply,Env,Destroy,TF app
    class State,EnvFile data
    class Hub external
    class Admin,Vars client
```

| Concept | In this repo |
|---|---|
| **Versions** | Terraform ≥ 1.10, `aws ~> 5.0`, `random ~> 3.6` (`versions.tf`); the provider lock file is committed. |
| **State** | kept **remotely in S3**, not on your laptop. `bootstrap.sh` creates the bucket (versioned, encrypted, public access blocked) and writes `backend.hcl`; the `backend "s3" {}` block is left empty on purpose and filled in from it. Locking uses S3's own lock file (no DynamoDB table). The state bucket is deliberately *not* managed by the Terraform that uses it, so `terraform destroy` leaves it. |
| **Inputs** | `variables.tf`: `region`, `api_domain`, `budget_email`, `max_nodes` (4), `max_lifetime` (6h), `monthly_budget_usd` (50), `allowed_cidrs` (none), instance sizes. Cost caps written here end up in SSM and become the API's settings. |
| **Tags** | the provider tags **every** resource `project=protops`. `destroy.sh` uses the tag to list leftovers (instances, volumes, RDS, ECR, buckets) after the destroy. |
| **Generated secrets** | `random_password` makes the DB password, the API key and the token-signing secret; they land in SSM and in Terraform's state. |
| **Outputs** | `api_url`, `api_key`, `registry`, `api_host_ip`, ...; `env.sh` writes them into `protops_aws.env`. |
| **One caveat** | a change to the boot script **replaces** the API host (`user_data_replace_on_change`), which means a new machine, a brief outage and a new certificate request. |

#### What happens on a cloud run

Two commands, in this order: `run submit` writes the run and rents nothing; `runner start` rents the VMs.

```mermaid
sequenceDiagram
    autonumber
    participant U as protops CLI
    participant C as Caddy (TLS)
    participant A as API (guards + SkyPilot)
    participant E as EC2
    participant V as GPU VM runner
    participant D as RDS / S3

    Note over U,D: 1 · run submit: queue the run (nothing is rented)
    U->>C: run submit --model mock-model --gpu T4 (HTTPS + API key, after the CLI read your files, the API pins the image at start)
    C->>A: plain HTTP, localhost
    A->>A: the job maker's submit() runs HERE, on the API host: resolves the inputs, writes RUN-7 and its shards
    A->>D: the queued run (database)
    A-->>U: RUN-7
    Note over U,D: 2 · runner start: rent the GPU VMs and start the runners
    U->>C: runner start --run RUN-7 --n-parallel 2 (HTTPS + API key)
    C->>A: plain HTTP, localhost
    A->>A: cost guards: max VMs, monthly budget, add --max-lifetime
    A->>E: SkyPilot launches 2 VMs (gpu_vm group, gpu-vm role)
    E-->>V: boot, pull the runner image from ECR
    V->>C: claim a shard (HTTPS + run token)
    C->>A: request
    A->>D: read / write (the only DB and S3 client)
    A-->>V: shard, then its results are posted back the same way
    V-->>E: run done or --max-lifetime reached: VM is removed
```

#### Spot: the price, the wait and the deadline

`--spot` rents spare capacity at a discount. Under it AWS does the pricing and SkyPilot does the waiting; protops adds only a
deadline and a preview.

| Who | Does what |
|---|---|
| **AWS** | sets the going spot rate per instance type and zone (not a bid; it moves slowly and never exceeds on-demand); refuses a launch with no free capacity or no spot vCPU quota (`L-3819A6DF`, 0 on a new account) |
| **SkyPilot** | a managed job retries the *first* launch for ever (60 s apart), across zones, and shows `STARTING` meanwhile; relaunches a node AWS took back. It has no max price and no timeout of its own (read in its 0.14.1 source: `sky/jobs/recovery_strategy.py`) |
| **protops** | `--dry-run` shows the going rate and your quota before you spend; `--spot-wait 12h` stores a deadline on the run (`runs.spot_wait_until`) and the API cancels the job after it; the runner refuses to start past `--start-by` |

```mermaid
flowchart LR
    %% INPUT
    User["👤 You<br/>runner start --spot<br/>--spot-wait 12h"]

    %% APPLICATION
    subgraph API["protops API"]
        Start["⚙️ start<br/>records runs.spot_wait_until"]
        Sweep["⏰ next request that touches the run<br/>(status, launch poll, start)"]
    end

    %% EXTERNAL
    subgraph Cloud["SkyPilot + AWS"]
        Job["🔁 managed job STARTING<br/>retries every 60 s<br/>no GPU, controller VM ~$0.08/h"]
        Spot["☁️ spot GPU VM"]
    end

    %% DATA
    Run[("🗄️ Run row<br/>spot_wait_until")]

    %% FLOW
    User --> Start
    Start --> Run
    Start --> Job
    Job -- "capacity found" --> Spot
    Spot -- "runner registers:<br/>deadline cleared" --> Run
    Sweep -- "deadline passed,<br/>no runner" --> Job
    Sweep -. "reads" .-> Run
    Job -- "cancelled: controller stops billing" --> Done(("end"))

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px

    class Start,Sweep app
    class Run data
    class Job,Spot external
    class User client
```

**What a wait costs.** No GPU is rented while the job is `STARTING`, but the jobs-controller VM (about 8 cents an hour) stays up for
as long as any job exists, so an unbounded wait is a slow leak: that is the reason for the deadline. The deadline lives in the API,
not in the CLI, because a closed laptop must not leave the wait running; and in the runner (`--start-by`) because capacity can
arrive just after the deadline. The API has no scheduler of its own (v1): it cancels an overdue wait on the next request that
touches the run (`run status`, the CLI's launch poll, another start).

**Other clouds.** The waiting is SkyPilot's and works on any cloud it supports; the price preview is AWS only (a `SpotPrices` per cloud,
chosen by `PROTOPS_SKY_INFRA`, `protops_launchers/spotprice.py`). Azure bills spot at a going rate with an optional max price; GCP spot
has a fixed discount and no bidding, and its flex-start queue is a different mechanism. Adding them is a follow-up, and the AWS-only parts
of this repo (`infra/aws`, ECR, the instance profiles) would need their own counterparts first.

#### What it costs

| Always, while the hub exists | Roughly | Only during a run |
|---|---|---|
| API host (`t3.medium`) | ≈ $30/month | GPU VMs: instance price × VMs × hours (spot is cheaper) |
| RDS (`db.t4g.micro`, 20 GB) | ≈ $15/month | SkyPilot's jobs-controller VM (`c6i.large`, about 8 cents an hour, only while jobs run; it deletes itself after 10 idle minutes) |
| ECR, S3, SSM parameters, the Elastic IP | cents to a few dollars | public IPv4 addresses are billed by AWS per hour, also on rented VMs |

`apply.sh` quotes ≈ $45/month for the always-on part (check current AWS prices, they are not in this repo). The caps
`max_nodes`, `max_lifetime` and `monthly_budget_usd` limit the per-run part; the budget alarm is the outside check.
`scripts/cloud/destroy.sh aws` removes everything and then lists anything tagged `project=protops` that is still there.

#### Known gaps and what is unverified

Found while reading the code for this section. None is fixed here.

- **Applied once**, with the mock model on one on-demand T4. Not yet exercised: `--spot` (and `--spot-wait`, the price preview) and reclaim, more than one VM, `run shell` on a VM, a real GPU model, the cost guards against real spend.
- **Port 22 of the VM group is open to the internet** (`vm_ssh_cidrs`, default `0.0.0.0/0`): SkyPilot reaches its VMs by public address from a controller whose address changes. Key-only; a deliberate trade-off. The alternative is private IPs and a NAT gateway (about $32/month).
- **No ssh on the API host**, by design: use SSM (`scripts/cloud/host.sh '<command>'`; the role has the managed policy).
- **Caddy's certificate is not on a volume** (see TLS above): re-creating the container or the host re-requests it.
- **Terraform state holds secrets** (DB password, API key, token secret). Whoever can read the state bucket has the keys to the hub, so keep it private and limit who can read it.
- **One machine, one AZ for the API and the DB:** no failover. It is a lab-scale tool; a restart is safe (runners retry), a long outage is not.
- **One shared API key** (v1, trust-based); identity is a label (`PROTOPS_USER`).

