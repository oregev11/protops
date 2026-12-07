# protops_runner: serve one run

The **runner** (`runner.py`, `protops runner run --run RUN-n`) is a process on the
machine with the GPU. It serves **one run**: it claims that run's
**shards** one after another, starts each shard's model **next to itself** on the GPUs it
leased (none for a CPU run), drives it, and exits when nothing is left. It needs `PROTOPS_API_URL` and
`PROTOPS_API_TOKEN` and **nothing else** (no DB, no storage: it works through the API;
there is no other way to start one).

For each shard the runner calls `protops_job_maker.start_job`, then runs the per-shard loop in
[`protops_orchestrator`](../protops_orchestrator/README.md) (poll the model, write the results,
keep progress). The dependency goes one way: **runner → orchestrator**, never back.

The runner runs unattended, so this page is what to read when one misbehaves.

## Run a runner

```bash
protops runner run --run RUN-7                       # every unfinished shard of RUN-7, then exit
protops runner run --run RUN-7 --shard 2             # only shard 2; a failed one is re-run
protops runner run --run RUN-7 --gpu A10G --force    # a GPU other than the run asked for
protops runner run --run RUN-7 --n-parallel 4        # 4 shards at once: 4 child runners, one GPU each
RUNNER_GPUS=0,1 RUNNER_GPU_TYPE=A10G protops runner run --run RUN-7   # default: nvidia-smi, else no GPUs
docker run --rm -e PROTOPS_API_URL=http://host.docker.internal:8000 -e PROTOPS_API_TOKEN=$(protops run token RUN-7) \
  -v /var/run/docker.sock:/var/run/docker.sock protops runner --run RUN-7   # the image's `runner` role
```

```
 runner start:  GPU check (run's GPU, or --gpu + --force; missing hardware = error)
                · re-open a failed --shard · register HST (name, GPUs, type) + RNR (run_id)
 each shard:    lease the GPUs it needs → claim the run's next shard (SKIP LOCKED) → drive → release
                  drive: queued  → start_job (LocalDockerProvider on the leased GPUs,
                                   or the --model-endpoint container) → orchestrator loop
                         running → taken over from a dead runner: adopt its model if it
                                   still answers → orchestrator from the shard's cursor;
                                   no model → restart the shard (partial outputs deleted) → start_job
 heartbeat 5 s: runner + leases + host · `draining` set elsewhere → finish, then stop
                · own heartbeat stale (laptop slept) → write nothing more, hand back, exit
 exits:         done · stopped (drained) · sigterm · lost_claim · crashed
```

**Shards in parallel** (`--n-parallel K`, `parallel.py`): the runner becomes a
**parent** that starts K **child runners**, each a full runner process with its own
`RNR-n`, GPU lease and model, pulling the run's shards until none is left. The parent
heartbeats, passes `runners stop` and SIGTERM on to its children, and exits when they
have. It starts at most K children, at most one per unfinished shard and, for a GPU run,
only as many as the free GPUs hold (it warns when that's fewer than K). `--shard` implies
one runner.

```
 protops runner run --run RUN-7 --n-parallel 2
   parent RNR-7 ─► child RNR-8 (GPU0): SHD-0 → SHD-2 → none left → exit
                └► child RNR-9 (GPU1): SHD-1 → SHD-3 → none left → exit
   parent exits when both have · a child that dies leaves its shard to a sibling
```

**Exactly once across a takeover:** every page is written in one transaction that
first locks the shard row and checks that this runner still owns it. A runner that
lost its shard (it was asleep, another runner took over) writes nothing more and
stops (`RELEASED`). The new owner resumes from the shard's committed cursor.

**No model to adopt** (another machine, or the container is gone): a fresh model
can't continue from the old one's cursor, so the shard is **restarted**: its
partial outputs are deleted and it is redone from its first item (decision "a",
2026-10-11). Exactly once is kept; at most one shard's work is redone.

**A lease follows its shard's model:** when a runner dies, its GPU stays leased
while the shard is unfinished (the model may still run there). A runner on the
same machine that takes the shard over inherits that lease; one elsewhere
releases it.

## Tests

```bash
pipenv run pytest tests/protops_runner -q     # real Postgres, scripted model container
```
