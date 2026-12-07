# scripts/lab: lab box helpers

Scripts for [setup part B](../../docs/setup.md#b-lab-box-setup) (a machine your lab owns, with the API on it).
`ec2_labbox.sh` is for **renting** a box on AWS; skip it if you already have a workstation or server.

| Script | What it does | Cost |
|---|---|---|
| `ec2_labbox.sh` | An EC2 box to serve as the lab box (GPU by default, or a cheap CPU one), with the repo copied onto it | **bills while it exists** (~$1/h GPU, ~$0.08/h CPU) |
| `smoke.sh` | Checks a real lab box end to end (8 items, 2 runners, every item written once) | uses the box's GPUs |
| `api_sql.py` | One read-only SQL statement through the API's SQL console | free |

## `ec2_labbox.sh`: rent a lab box on AWS (optional)

```mermaid
flowchart LR
    %% INPUT
    Laptop["💻 Your laptop<br/>repo + ssh key"]

    %% EXTERNAL
    subgraph AWS["☁️ AWS (one region)"]
        Box["🖥️ g5.xlarge lab box<br/>~/protops"]
        Disk[("💾 200 GB disk")]
    end

    %% FLOW
    Laptop -->|"up: key pair, security group, launch"| Box
    Laptop -->|"sync: rsync of git ls-files"| Box
    Box --- Disk
    Laptop -->|"ssh"| Box

    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px
    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    class Laptop client
    class Box app
    class Disk data
```

One-liners (from the repo root; needs the `aws` CLI with credentials, `rsync`, and `~/.ssh/id_ed25519(.pub)`):

```bash
scripts/lab/ec2_labbox.sh up        # launch the box and copy the repo to ~/protops (no GitHub login needed)
scripts/lab/ec2_labbox.sh ssh       # open a shell on it; then docs/setup.md B.1 (skip its git clone)
scripts/lab/ec2_labbox.sh sync      # re-copy after local edits, or after stop/start gave the box a new IP
scripts/lab/ec2_labbox.sh status    # state and public IP
scripts/lab/ec2_labbox.sh stop      # pause when idle: no compute cost, the disk (~$16/month) is still billed
scripts/lab/ec2_labbox.sh start     # resume (new public IP)
scripts/lab/ec2_labbox.sh destroy   # terminate the instance and delete its security group (disk gone)
```

Settings (env, all optional): `AWS_REGION` (us-east-2), `INSTANCE_TYPE` (g5.xlarge, 1x A10G, ~$1/h on-demand),
`DISK_GB` (200), `MY_CIDR` (this machine's public IP /32: ssh and `:8000` are open to it only),
`MAX_HOURS` (unset = never): the box powers off and **terminates** after that many hours.

A throwaway CPU box to hand-test the lab setup (cents; Docker is installed on first boot, ~2 min; no GPU runs):

```bash
INSTANCE_TYPE=t3.large MAX_HOURS=3 scripts/lab/ec2_labbox.sh up
```

What `sync` copies: the files `git ls-files --cached --others --exclude-standard` lists, so git-ignored files
(`.env`, `.venv`, `plans/`) and `.git` stay home. Nothing is deleted on the box, and there is no `git pull` there:
edit on your laptop and run `sync` again.

If ssh times out: your public IP changed since `up` (the security group only allows the one it saw), or the box is still booting.
