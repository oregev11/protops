# Workflows and recipes

**[protops](../README.md)** › **[Docs](README.md)** › Workflows

Copy-paste recipes for the usual jobs. Every step is a run (`RUN-n`); the output of one run feeds the next with
`--sequences RUN-n`. Use the `RUN-n` your own `submit` printed, not the numbers below. For a slow walk-through with real data see [Tutorials](tutorials.md).

## 1. Design sequences for a backbone, then score them
Needs the `esm-if` image (`protops build esm_if`) and a structure (`protops structures import x.pdb` prints its `STR-n`).
To fetch what a run made: `protops structures get --run RUN-5 --out ./structs`.

```bash
protops run submit --model esm-if --task generate --structures STR-1 --param chain=A --param num_samples=5 --start-runner   # RUN-1
protops run wait RUN-1
protops run submit --model esm-if --task score --sequences RUN-1 --structures STR-1 --param chain=A --start-runner          # RUN-2: the designs, scored
protops run wait RUN-2 && protops run result RUN-2 --format csv --out designs_scored.csv
```

## 2. Score a library of your own sequences and rank it
No structure needed with `esm2`.

```bash
protops run submit --model esm2 --task score --sequences library.fasta --start-runner
protops run wait RUN-3 && protops run result RUN-3 --format csv --out ranked.csv     # esm2_ll, esm2_perplexity per sequence
```

## 3. Repeat a result exactly
Months later, on another machine: the same inputs, shards and recorded model image.

```bash
protops run status RUN-2         # what made it: model image, code commit, bleaching recipe, runner
protops run reproduce RUN-2      # queues RUN-4 as a copy (add --rebuild if the image is gone), then start it as usual
```

## 4. Let an agent drive it
An agent (for example Claude Code) uses the same commands. `run wait` blocks until the run ends and exits 1 unless it succeeded.
`protops run status`, `run logs`, `run list` and `protops dashboard --open` show progress.

```bash
# queue a run and start its runner, wait for it, then read the outputs (use the RUN-n that submit printed)
protops run submit --model mock-model --task generate --sequences tests/fixtures/example.fasta --start-runner
protops run wait RUN-3 && protops run result RUN-3
```

## 5. Work with models
```bash
protops build esm_if                      # build a model's image from models/<folder>
protops models list                       # the models runners can get (the hub's when you are logged in; --local: built on this machine): the names to type after --model
protops models inspect mock-model         # run the image and print its /metadata (tasks, params, bleaching recipe)
```

## 6. Add a model
With Claude Code: type `/create-model-wrapper` and point it at a Hugging Face id, a git repo or a Docker image. It writes
`models/<name>/` (adapter, `main.py`, Dockerfile, README) and its tests, then builds and smoke-tests the image.
An adapter is a class with `load()` (loads the weights once) and one method per task, marked `@task("score")` or
`@task("generate")`, that yields one `SequenceRecord` per result; the shared harness does the rest.

Without Claude, scaffold the boilerplate and fill in the `TODO`s yourself:

```bash
pipenv run python scripts/new_model.py my_model --source <hugging-face-id> --source-type huggingface --task score
grep -rn "TODO(create-model-wrapper)" models/my_model tests/models/test_my_model.py     # what is left to write
protops build my_model && scripts/smoke_model.sh my_model                               # build it, then walk its 4 endpoints
```

Rules each file follows: [models/README.md](../models/README.md#adding-a-model). The harness, the contract and the adapter
interface: [src/protops_model_harness/README.md](../src/protops_model_harness/README.md).
