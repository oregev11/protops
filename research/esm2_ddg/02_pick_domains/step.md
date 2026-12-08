# 02 · Choosing the domains and writing their sequence files

## What this is about

A **domain** is a small protein that folds on its own; the ones here are ≤72 residues. Each has a
**wild-type** sequence — the unmutated original — and a set of measured **mutants**, each differing
from it at one position (a **single point mutation**, written `A12G`). **ΔΔG** is the measured
change in folding stability, in kcal/mol, positive meaning sturdier in this dataset's convention
(proved in step 01).

A **FASTA** file is the plain-text format for sequences: a `>` header line, then the letters. It is
what the model takes as input. **ESM-2** is the protein language model we will score with; it has a
length limit and refuses a mutant whose length differs from the wild type it is scored against, so
every mutant sequence has to match its wild type exactly in length.

The goal of this research is to find out whether ESM-2's score can stand in for a measured ΔΔG, for
**single point mutations**. This is step 2 of 8. Step 01 handed over a validated ground truth:
191,984 single mutations across 181 natural domains, with the numbering and the sign convention both
proved.

The goal of this step is to choose which domains to spend GPU money on, and to write the exact files
the model will read: one wild-type sequence per domain, one FASTA of mutants per domain, and a join
table binding every FASTA header to its measured ΔΔG.

For that purpose we rank the qualifying domains by how many usable single mutations they carry, take
40, and enforce the length gate here rather than discovering it when a paid run fails. We expected
roughly 40,000–50,000 mutations over about 2,000–2,500 residues, and the length gate to pass 100%.

## What this step gave

The step results gave **40 domains, 43,456 distinct single-mutant molecules across 2,431 residues**, inside the
expected range, with the length gate passing **100.000%** and **15,218 repeat measurements of the same molecule** collapsed to the tightest-confidence
replicate, so no molecule is counted twice.

**The caveat is the selection itself, and it is this research's main limitation.** These 40 domains
were chosen by an earlier, wider version of this research that ranked by *double*-mutant count. For
a singles-only study that criterion is irrelevant — and the gate that produced the candidate pool
was also a doubles gate. See below.

## Visual summary

![](plots/summary.png)

```
  181 natural domains with >=100 usable single mutations
        │
        │  ranked by single-mutant count  (what a singles-only study WOULD rank on)
        │  ...but the 40 actually scored were pinned from the doubles-ranked revision
        ▼
   40 domains  ·  43,456 single-mutant molecules  ·  2,431 residues
        │
        ├─ length gate   43,456 / 43,456 match their wild type   100.000%
        └─ duplicates    4,249 collapsed to the tightest CI

  25 of these 40 are in the singles-richest 40
```

## The plots

### Why these 40 — and why that question has an awkward answer

![](plots/selection.png)

**What it shows:** left, every qualifying natural domain ranked by its number of usable single
mutations, with the 40 that were actually scored highlighted wherever they fall in that ranking.
Right, each chosen domain's mutation count against its length in residues — length is what the GPU
pays for.

**How to read it:** if the selection had been made for this research, the coloured bars would be the
leftmost 40. They are not.

**Takeaway:** **25 of the 40 scored domains are among the singles-richest 40.** The selection
is inherited, not chosen. It is not a thumb on the scale — the ranking was on measurement *count*,
never on how well the model performs — but it is not what a singles-first study would have picked,
and the report's limitations say so.

### The chosen domains and what they cost

![](plots/summary.png)

**What it shows:** left, the 40 domains and their mutation counts; middle, the distribution of
domain lengths; right, the handoff to step 03 in numbers — what goes in, what the run costs, what
comes out.

**How to read it:** the GPU cost is driven by **residues**, not by mutations. Masked-marginal
scoring runs the wild type once per position and then every mutant of that domain is a lookup, so
2,431 residues is 2,431 model passes regardless of how many mutants hang off them.

**Takeaway:** 2,431 residues is roughly four minutes of T4 time, a few cents of compute — the real
cost in step 03 turned out to be VM start-up, not the model.

### What the ground truth looks like for one domain

![](plots/mutation_map_3DKM.png)

**What it shows:** every measured single mutation of 3DKM as a heat map — residue position along the
x axis, the amino acid it was mutated *to* on the y axis, colour being measured ΔΔG. Grey means not
measured. Below it, the mean measured ΔΔG at each position.

**How to read it:** a dark red column is a position where almost any substitution is damaging —
structurally critical. A pale column is a tolerant position.

**Takeaway:** sensitivity is strongly positional: some columns are uniformly damaging, others are
uniformly tolerant. That is the structure step 06 returns to, when it finds that ESM-2 agrees about
*which positions* matter far better than about *which substitution* to make there.

## Runs and commands

This step submitted **no runs** and spent nothing — it only reorganises step 01's source into the
files the model needs.

| RUN | model | task | GPU | in / out / failed |
|---|---|---|---|---|
| — | — | — | — | no model involved in this step |

```bash
bash research/esm2_ddg/02_pick_domains/run.sh
```

It re-reads the original Zenodo CSV rather than step 01's outputs, so the folder stands alone.

**The selection is pinned.** If `data/wildtypes.fasta` already exists, the step keeps exactly the
domains listed in it and says so. That is deliberate: step 03 submitted one paid run per domain
against these very files, so a re-run after a parsing change must not silently swap a domain out
from under RUN-50 … RUN-85. Deleting that file forces a fresh selection.

## Result in words

The mechanical part worked exactly as intended. The length gate is the one that would otherwise have
cost money: ESM-2 rejects a mutant whose length differs from its wild type, and we would have
discovered that one paid run at a time. Enforcing it here turned a possible run failure into a
counted, zero-cost check, and it passed completely.

**The selection is the honest problem with this step.** The 40 domains were ranked by double-mutant
count when this research still covered double mutations; doubles were the scarce resource then, so
they decided the ranking. Narrowing to singles makes that criterion meaningless. Worse, the pool it
ranked was itself gated on having ≥100 of *both* kinds, which excluded 50 natural domains that have
plenty of singles.

Two things make this a limitation rather than a flaw:

- **It is not selection on the outcome.** The ranking used measurement *count*, which is a property
  of how the original library was built, not of how well ESM-2 does. We checked the obvious
  confounds across the 34 domains eventually scored — per-domain ρ against domain size (−0.21),
  length (−0.27), mutational depth (−0.04) and ΔΔG spread (+0.10) — and none is significant. But
  n = 34 is a weak test, so the honest phrasing is "no association detectable", not "no bias": a
  confound of |ρ| < 0.3 cannot be excluded.
- **The fix is cheap and was declined deliberately.** Re-ranking by singles and scoring the ~27 new
  domains would cost about $2 of T4 time. This revision was instructed to use existing data, so the
  pin stays and the caveat is written down instead.

**What this sets up.** Step 03 submits one `esm2 score` run per domain against the FASTAs written
here. The `data/mutations.csv` join table is what every later step uses to attach a measured ΔΔG to
a model score, so the FASTA headers and that table have to agree exactly — which is why both are
written by this one script rather than assembled later.
