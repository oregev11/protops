# Deep dive: bleaching

**[protops](../../README.md)** › **[Docs](../README.md)** › Bleaching

### Bleaching: cleaning inputs for each model

Real inputs are rarely ready for a model. A PDB file carries waters, ligands, alternative atom
positions and sometimes DNA chains; a sequence carries gaps, a trailing `*`, or letters like `X`.
Every model is picky in its own way, so protops **bleaches** each input for the model that will
read it. *(The steps live in
[`protops-prep`](../../src/protops_prep/README.md).)*

**The logic, in five rules**

1. **The model owns its recipe.** A recipe is an ordered list of small named steps
   (`keep_chains`, `drop_water`, `strip_gaps`, `max_length`, …), declared by the model and served on
   its `/metadata`. A model that declares none gets `strip_gaps → reject_outside_alphabet`.
2. **Bleaching happens where the model runs.** When a shard starts, protops starts the model,
   reads *its* `/metadata`, and bleaches that shard's items with *that* recipe. `submit` can't do it:
   it starts nothing, so it can't ask the model.
3. **The model is pinned when the run starts, so every shard bleaches the same way.** The API checks the image exists
   where the runner will pull it, then stores its digest (`…@sha256:…`) and build commit on the run, so a moved
   `latest` tag changes nothing after that. (A digest given at submit is that pin already.) A `--model-endpoint` run
   stores the `/metadata` fingerprint (`name`, `version`, `prep`, `contract_version`, `tasks`); if
   the container later answers differently, the run fails and names the field.
4. **Nothing is changed silently, and nothing is sent half-cleaned.** A step either cleans (and
   says what it removed: "removed 3 HOH") or rejects the item with a reason ("X at position 6").
   A rejected item is **skipped**, never sent. A residue is never deleted or replaced.
5. **The catalog is never touched.** Bleaching works on a copy. Scores point at the *original*
   row (`SEQ-9`), so two models with different recipes can score the same input.

```mermaid
flowchart LR
    %% INPUT
    Submit["⌨protops run submit<br/>--model IMAGE  [--prep step.setting=value]"]

    %% APPLICATION
    subgraph SubmitSide["At submit · laptop"]
        Check["check --prep names<br/>against the step registry"]
        Pin["pin the model<br/>image digest / endpoint fingerprint"]
    end

    subgraph ShardSide["At start_job · runner, once per shard"]
        Meta["model's recipe<br/>from GET /metadata<br/>+ this run's --prep overrides"]
        Bleach["run each step on each<br/>of the shard's items"]
    end

    %% DATA
    Rows[("run + shard rows<br/>runs.prep.recipe · run_shards.prep<br/>notes and skips")]

    %% EXTERNAL
    Model["model container<br/>POST /run: clean items only"]

    %% FLOW
    Submit --> Check --> Pin
    Pin -->|every shard starts the same model| Meta
    Meta --> Bleach
    Bleach -->|clean items| Model
    Bleach -->|what changed · what was skipped, and why| Rows

    classDef app fill:#eef2ff,stroke:#6366f1,stroke-width:1.5px
    classDef data fill:#ecfdf5,stroke:#10b981,stroke-width:1.5px
    classDef external fill:#fff7ed,stroke:#f97316,stroke-width:1.5px
    classDef client fill:#f8fafc,stroke:#64748b,stroke-width:1.5px

    class Check,Pin,Meta,Bleach app
    class Rows data
    class Model external
    class Submit client
```

**What happens to one input**

```
 PDB text ──► keep_chains ──► first_altloc ──► drop_water ──► drop_hetatm(keep=HEM) ──► to the model
              "dropped chain C (DNA)"   "1 alt position"   "removed 3 HOH"   "removed 1 SO4"     (notes)

 "MKV*X" ──► strip_gaps ──► reject_outside_alphabet ──✗  skipped: "X at position 5"   (never sent)
```

**What can go wrong, and what it does**

| Situation | Result |
|---|---|
| One input is rejected by a step | that input is skipped; the rest of the shard runs |
| Every input of a shard is skipped | the shard **succeeds** with 0 produced, and its model stops at once |
| Nothing at all was sent, across all shards | the run **fails** |
| `--prep` names a step or setting protops doesn't know | `submit` refuses (a typo) |
| `--prep` names a step the *model's* recipe doesn't have | the whole run **fails** when the first shard starts (every shard would hit it) |
| The endpoint no longer matches its pinned fingerprint | the run **fails**, naming the field |
| A shard is restarted | it bleaches again (same pinned model, same result); an *adopted* model is not re-bleached |

**Seeing it**

```bash
# preview, before submitting: the image's own recipe, read without loading weights (about a second, no GPU)
protops run prep --model protops-model-esm-if:latest --structures tests/protops_prep/fixtures/mixed.pdb
protops models inspect protops-model-esm-if:latest      # the recipe as a table, plus a contract check

# change one setting of the model's own steps, for this run only (never adds a step)
protops run submit --model protops-model-esm-if:latest --task score --structures STR-31 \
        --prep drop_hetatm.keep=HEM

# after the run: the recipe that ran, and per-input notes
protops run status RUN-7
# and the skipped inputs, next to the scores ("SEQ-9 skipped by reject_outside_alphabet: X at position 6 …")
protops run result RUN-7
```

The run records the model's own name and version from `/metadata` (never the image tag), the
effective recipe on the run, and each shard's notes and skips on the shard; `run status` and the
report merge them. To add a step or change a model's recipe, see
[`protops-prep`](../../src/protops_prep/README.md#adding-a-step).

---

