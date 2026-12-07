# Choose your setup

**[protops](../README.md)** › **[Docs](README.md)** › Choose your setup

protops runs in three setups. They use the same code, the same images and the same `protops` command. What differs is
**where the API lives and where the models run**: the API is the only thing that talks to the database and the storage, and it
starts the runners. Your terminal needs only the API's address (and its key, if it has one).

A **lab box** is a shared machine with GPUs that your lab owns (a workstation or server in the corner). You reach it over SSH, and
its API runs on it, so everyone in the lab uses the same box.

```mermaid
flowchart LR
    %% INPUT
    You["👤 protops CLI<br/>(your laptop)"]

    %% APPLICATION
    subgraph Local["A. Local (this machine)"]
        APIL["🌐 API :8000"]
        RL["⚙️ runner + models<br/>(docker)"]
    end
    subgraph Box["B. Lab box"]
        APIB["🌐 API :8000"]
        RB["⚙️ runner + models<br/>(docker, GPUs)"]
    end
    subgraph Cloud["C. Cloud (your AWS account)"]
        APIC["🌐 API host :443"]
        RC["⚙️ runner + models<br/>(rented GPU VMs)"]
    end

    %% DATA
    DBL[("🗄️ Postgres + 📦 storage<br/>this machine")]
    DBB[("🗄️ Postgres + 📦 storage<br/>on the box")]
    DBC[("🗄️ RDS + 📦 S3")]

    %% FLOW
    You -->|PROTOPS_API_URL=localhost:8000| APIL
    APIL --> DBL
    APIL -->|starts, with a run token| RL
    RL -->|token only| APIL
    You -->|PROTOPS_API_URL=lab-1:8000 + key| APIB
    APIB --> DBB
    APIB -->|starts, with a run token| RB
    RB -->|token only| APIB
    You -->|PROTOPS_API_URL=https://api.you + key| APIC
    APIC --> DBC
    APIC -->|"rents (SkyPilot), run token"| RC
    RC -->|token only| APIC

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    class APIL,APIB,APIC,RL,RB,RC app
    class DBL,DBB,DBC data
    class You client
```

| | Local | Lab box | Cloud |
|---|---|---|---|
| The API runs on | your laptop (`docker compose`) | one shared Linux machine you can ssh to | one small AWS server behind HTTPS |
| A run executes on | containers on your laptop | containers on that machine, on its GPUs | GPU VMs rented for the run, then deleted |
| Close the laptop? | the run stops | the run goes on | the run goes on |
| Good for | trying protops, developing, CPU models | a lab that already owns a GPU server | no GPU of your own, pay only while a run lasts |
| Cost | nothing | nothing extra | about $1.50 a day while the hub exists, plus GPU time per run |
| How to set it up | [setup A](setup.md#a-local-setup) | [setup B](setup.md#b-lab-box-setup) | [setup C](setup.md#c-cloud-setup-aws) |
| First run | [Tutorial 1](tutorials.md#tutorial-1-your-first-run-on-your-laptop) | [Tutorial 2](tutorials.md#tutorial-2-your-first-run-on-a-lab-box) | [Tutorial 3](tutorials.md#tutorial-3-your-first-run-in-the-cloud) |

> **What is "the hub"?** The always-on part of the cloud setup, in your AWS account: one small server running the API (with HTTPS), a database,
> a bucket and a registry. It bills about $1.50 a day while it exists, even with no run; the GPU VMs are not part of it. Request GPU
> quota before you start ([setup C.0](setup.md#c0-prerequisites-once)): AWS can take days.

Not sure? Start local (the [Quickstart](../README.md#quickstart)): nothing you learn there changes later, because moving to a lab box or the
cloud only means running `protops login` against another API. Every step of each setup is in [docs/setup.md](setup.md); the cloud
design is in [AWS architecture](deep-dives/aws-hub.md#aws-architecture-the-cloud-hub-in-detail) and its cost in [What it costs](deep-dives/aws-hub.md#what-it-costs).

---

