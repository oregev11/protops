# protops_job_maker: making a job, starting its shards

*Formerly `protops_run_initiator` (renamed): since runners exist it no longer starts a run.
`submit()` makes the job; `start_job()` starts one shard's model for the runner.*

What `protops run submit` calls, in-process. It turns "run this model on
these inputs" into a **queued** RUN row with its GPU, its input items and its shards
(`shards=N` even item ranges, `shards.py`), and returns the run id. It starts nothing. `start_job(shard_id)` then starts one shard from those rows alone, sending
only that shard's items: it is what a runner calls.

## Quickstart

Two steps: `sources.py` turns user input into catalog ids, `submit()` runs on those ids.

```python
from protops_job_maker import submit
from protops_job_maker.sources import resolve_sequences, resolve_structures

run_id = submit(session, storage, task="score", params={"delay_s": 0.2}, gpu="A10G", shards=2,
                model_endpoint="http://localhost:8001",           # or model="image:tag" 
                sequence_ids=resolve_sequences(session, storage, "tests/fixtures/example.fasta"),
                structure_ids=resolve_structures(session, storage, "STR-31"))   # optional
```

From the shell: `protops run submit --model-endpoint … --task score --gpu A10G --shards 2 --sequences … --structures …`.

```python
from protops_job_maker import start_job
endpoint = start_job(session, storage, run.shards[0].id)   # provision, /health, POST /run; shard + run go running
```

## Sources: user input → catalog ids (`sources.py`)

The one place that reads user input. Each slot takes exactly **one** value, and the
result is a list of catalog ids for `submit()`:

```python
from protops_job_maker.sources import resolve_sequences, resolve_structures

sequence_ids = resolve_sequences(session, storage, "variants.fasta")   # or SEQ-142 · uuid · seq:MKTAY… · ids.txt · RUN-7
structure_ids = resolve_structures(session, storage, "STR-31")         # or uuid · target.pdb · ids.txt · RUN-7
```

| Slot | One item | Many items |
|---|---|---|
| sequences | `SEQ-142` · uuid · `seq:MKTAYIAK` | `.fasta`/`.fa`/`.faa` · `ids.txt` · `RUN-7` |
| structures | `STR-31` · uuid · `.pdb`/`.ent` | `ids.txt` · `RUN-7` |

- `ids.txt`: one handle or uuid per line; blank lines and `#` comments are skipped.
- `RUN-7`: the sequences (or structures) run 7 generated.
- `seq:`, FASTA and PDB values are imported into the catalog first (flushed, not committed).
- A wrong-slot value (`.pdb` in sequences, `STR-31` in sequences, …) raises `InputError` naming the problem.
- No web fetch: nothing is downloaded.

## Shapes: which ids make a run (`inputs.py`)

`submit(sequence_ids=…, structure_ids=…)` takes catalog ids only. Their counts pick the shape:

| Shape | Sequences | Structures | Item *i* gets |
|---|---|---|---|
| sequences only | N | — | sequence *i* |
| structures only | — | M | structure *i* (`sequence=None`) |
| N × N | N | N | sequence *i* + structure *i*, by position |
| N × 1 | N | 1 | sequence *i* + the one structure (copied into every item) |
| none | — | — | nothing: a params-only run (e.g. unconditional generation) |

Anything else (e.g. 3 × 2), an unknown id, or a bad model choice raises before any RUN
row is created. A run's pairing never links a structure to a sequence in the catalog.

Items are numbered `"1"`..`"n"`: that's the `item_id` the model sees and echoes back.
`submit()` records the manifest in the same commit as the RUN row: one `run_inputs` row
per item (with its readable id, `IPT-n`) and one `run_input_parts` row per `(kind, ref_id)`
it was given, so an item given a sequence and a backbone is one item with two parts. The manifest is the only record of what a run consumed.
A sequence used twice (e.g. against two structures) is two items with distinct ids.

## Bleaching: inputs cleaned for the model, when each shard starts

When bleaching runs: `submit()` bleaches nothing: it can't see an image's recipe
without starting it. It stores every input as given, checks that each `--prep
step.setting=value` names a step and setting that exist, and **pins the model**: an image to
its digest (`pin_image`), a `--model-endpoint` to its `/metadata` (`fingerprint`). The image's build commit is read from its OCI
labels and stored as `runs.build_record` (`image_build_record`); `protops run reproduce` copies a run's rows with
`reproduce.copy_run` (the stored inputs and shards, never `runs.request`, which holds paths as typed): see the root
README, "Reproduce a run".

`start_job()` starts the shard's model, reads its recipe from `/metadata` (a model with none
gets `strip_gaps → reject_outside_alphabet`), applies the run's `--prep` changes (settings of
the model's own steps only), and runs it on the shard's items (`inputs.raw_items_from_manifest` on the server, `protops_prep.bleach_items` on the runner):

- the model gets the **cleaned copy**; catalog rows are never modified, and every score refers
  to the original catalog row;
- an item the recipe can't clean (e.g. `X` for a model that can't read it) is **left out**, with
  its reason; a shard left with nothing to send **succeeds** at once with 0 produced (its model
  is stopped), and the run **fails only if no shard sent anything**;
- what it did is stored on the shard, `RUN_SHARD.prep = {notes, skipped, sent}`; the first shard
  also stores the effective recipe on the run (`RUN.prep.recipe`) with the model's own name and
  version. `protops_prep.outcome.merge` puts them together for `run status`, the run log, the
  report, and `run result` (which lists each skip on stderr);
- an override the model's recipe rejects, or an endpoint that now serves another model, **fails
  the whole run** (`fail_run`): every shard would hit it.

`preview()` (`protops run prep --model IMAGE | --model-endpoint URL`) runs the same bleaching
without creating a run; an image's recipe is read with `read_image_metadata` (the harness's
metadata-only mode: ~1 s, no weights, no GPU).

## Shards and GPU: how the run is split and what it needs (`shards.py`)

`submit(..., shards=N)` splits the run's input items into N contiguous,
even ranges, one `run_shards` row each (`shard_index` 0..N-1, `item_from`..`item_to`), fixed
for the run's life. `start_job` sends a shard only its own items. `gpu` is parsed into one
canonical form by `protops_core.gpus` (`a100:4` → `A100:4`, `cpu` → None) and stored as
`runs.gpu`; a runner compares it with its own `--gpu`.

```python
split_items(10, 3)                  # [(1, 4), (5, 7), (8, 10)]
parse_gpu("a10g:1"), gpu_count("A100:4")   # ('A10G', 4)
```

More shards than items, or `--shards` on a run with no inputs, is refused before any row
is written.

## Lifecycle

```mermaid
sequenceDiagram
    participant CLI as protops run submit
    participant I as submit()
    participant DB as protops-db
    participant R as runner
    participant C as protops-compute

    CLI->>I: task, params, gpu, shards, model/endpoint, sequence_ids, structure_ids
    I->>DB: shape check, --prep names, pin the model, RUN (queued) + inputs (unbleached) + SHD-1..N, commit
    I-->>CLI: run_id (nothing started)
    R->>DB: claim SHD-1
    R->>I: start_job(SHD-1)
    I->>C: start(pinned image): provision, /health, /metadata
    I->>DB: rebuild SHD-1's items, bleach with the model's recipe + --prep, record on SHD-1
    alt override rejected / endpoint changed
        I->>DB: RUN failed, every shard stops (fail_run)
    else nothing left to send
        I->>DB: SHD-1 succeeded, 0 produced
    else items to send
        I->>C: send: POST /run
        I->>DB: model_endpoint, SHD-1 + RUN running, commit
    end
```

The runner (`protops runner run --run RUN-n`, `protops_runner.runner`) is what calls
`start_job`, once per shard it claims, and then drives the shard.

## Tests

```bash
pipenv run pytest tests/protops_job_maker -q      # compute faked; real Postgres
# just the sources unit:
pipenv run pytest tests/protops_job_maker/test_sources.py -q
```
