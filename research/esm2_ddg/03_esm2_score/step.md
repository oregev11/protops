# 03 · Score every mutant with ESM-2 masked marginals

## What this is about

**ESM-2** (Lin et al. 2023) is a **protein language model**. It was trained on tens of millions of
natural protein sequences to do one thing: predict which **amino acid** — one of the 20 chemical
building blocks proteins are chains of — belongs at a position, given all the other positions. That
is the same objective as a text model filling in a missing word, and it was never shown any
information about structure, energy or stability. What it learns is how to tell a *natural-looking*
protein sequence from an implausible one. We use the 650-million-parameter checkpoint,
`facebook/esm2_t33_650M_UR50D`.

**Masked marginals** (Meier et al. 2021) is the standard way to turn such a model into a
mutation-effect score. Each position of the **wild type** — the original, unmutated sequence — is
hidden in turn and the model is asked what belongs there; that single pass returns a probability for
all 20 amino acids at that position. The score of a mutation is then the **log-probability** (the
logarithm of a probability, which makes these quantities add up rather than multiply) of the mutant
amino acid minus that of the wild-type one. In protops this score is called **`esm2_mm`**, and for a
mutant with more than one substitution it is the **sum** over the substituted positions. Negative
means ESM-2 finds the mutant less natural than the wild type.

**ΔΔG** is the experimentally measured change in folding stability caused by a mutation, in
kilocalories per mole (kcal/mol), with **positive meaning stabilizing** — a sign step 01 proved from
the data rather than assumed. That is the paper's convention (free energy of **unfolding**) and it is
the **opposite** of the common free-energy-of-*folding* convention, where a *negative* ΔΔG is the
stabilizing one. We follow the paper's unchanged; [`../README.md`](../README.md) states this in full.
A **single point mutation** changes the wild type at exactly one position; this research covers
those only.

One property of `esm2_mm` decides the shape of this step: it needs **no structure**, only sequence.
That is what makes it cheap enough to be interesting — and it also means the whole cost of this step
is driven by sequence length rather than by how many mutants we score.

The goal of this research is to find out whether ESM-2's sequence likelihood can stand in for a
measured ΔΔG, for single point mutations.

This is step 3 of 8, and the first one that runs a model. Step 02 handed over 40 natural domains
with their wild-type sequences and 43,456 mutant sequences, every one length-checked against its
wild type.

The goal of this step is to produce an ESM-2 score for every one of those mutants, join each score
to its measured ΔΔG, and take a first look at the correlation.

For that purpose we submit **one protops run per domain** — the wild type is a per-run parameter
(`--param wildtype=<sequence>`), so domains cannot share a run — using `protops run submit --model
esm2 --task score --param mode=masked --param wildtype=…`. The hardware choice follows
`models/esm2/README.md`'s `## Hardware` section, which measures this exact mode at a 2,808 MiB peak,
so a **T4 (16 GB, `g4dn.xlarge`, $0.53/h)** is the smallest GPU that fits and is what we ask for.
The work itself is tiny: masked-marginal mode runs the wild type's passes **once per run** and then
every mutant of that domain is a lookup, so the GPU does about 2,431 forward passes in total — one
per residue across all 40 domains — rather than 43,456.

We expect every item to score without error (the length gate in step 02 passed 100%) and a first
pooled correlation against measured ΔΔG of roughly ρ ≈ 0.4–0.6, based on published zero-shot
results for this class of model.

## What this step gave

**34 of the 40 domains scored, 37,373 single mutations, with zero item errors and zero measured
mutants left without a score.** The first pooled correlation against measured ΔΔG is **ρ = +0.407** —
inside the ρ ≈ 0.4–0.6 we wrote down beforehand, though at its bottom edge. Step 04 takes that
number apart and finds it is not the one to quote.

**Why 37,373 scored and not the 43,456 step 02 selected.** The difference is exactly the six
domains that never got a runner (below): 34 of 40 domains were scored, and within those 34 every
selected molecule has a score — the join reports **0 missing**.

One subtlety behind that clean join. The runs were submitted against the FASTAs as an earlier
revision of the parser wrote them, when a label like `F10Q:Y53Y` — whose second substitution
replaces a residue with itself — was filed as a *two*-substitution mutant. Those sequences were
scored anyway, and because a no-op substitution produces the identical sequence, the join (which
matches on the rebuilt sequence, not the label) finds a score for every molecule step 02 selected.
Step 02's de-duplication now keys on the molecule rather than the label, so each appears once.

**Caveat: 6 of the 40 domains are missing** (2L9R, 2MA4, 2K2A, 1YP5, 2OCH, 4UZW — RUN-78, 84, 86, 87,
88, 89). They were submitted but never got a runner, because the API could not accept that many
concurrent `runner start` calls (see "What went wrong" below), and the user chose to proceed without
them rather than spend the extra ~$0.35. They are a **cost-driven, not a result-driven** omission:
no domain was dropped for being inconvenient, and the 6 missing ones were picked by the API's
failure pattern, which has nothing to do with the biology. Every later step runs on these 34.

## Visual summary

```
  02_pick_domains                03_esm2_score (this step)              out
  ---------------                -------------------------             ---
  40 domains                     40 runs submitted  (queued only)
  43,456 mutants        ──►      34 runs served on a T4 GPU      ──►    37,373 scored
  2,431 residues                  6 runs never got a runner  ✗                0 missing
                                 2,074 residues actually scored               0 errors
                                 ~52 s GPU per domain

  first look:   pooled ρ = +0.407   (step 04 decomposes it)
```

![](plots/summary.png)

## The plots

![](plots/score_distributions.png)

**What it shows:** the distribution of the ESM-2 score (`esm2_mm`, log-probability units) across all
37,373 scored single mutations, from the 34 `esm2 score` runs RUN-50 … RUN-85.

**How to read it:** negative means ESM-2 finds the mutant less natural than the wild type. The bulk
sitting left of zero is the model saying, correctly, that most mutations make a protein look less
like a real one.

**Takeaway:** a long left tail and a thin right one — the same asymmetry the *measurements* show in
step 01, which is the first hint that the two are related at all. Note this is purely a property of
the *predictions*: no measured ΔΔG is involved in this panel.

![](plots/position_map_3DKM.png)

**What it shows:** domain 3DKM (RUN-50, 72 residues, the pilot), with **residue position on the X
axis** and the 20 amino acids on the Y axis; colour is the ESM-2 score for substituting that residue
to that amino acid.

**How to read it:** a dark column is a position where ESM-2 dislikes nearly every substitution —
its reading of a buried or otherwise constrained site. A pale column is a position it considers
tolerant.

**Takeaway:** the constraint is strongly position-dependent rather than smeared evenly across the
domain, which is what makes a position-aware comparison against measured ΔΔG worth doing at all
(step 06 puts these same positions on the 3D structure).

## The runs

| | |
|---|---|
| runs | RUN-50 … RUN-85 (34 succeeded); RUN-78, 84, 86, 87, 88, 89 never started |
| model | `esm2` / `esm2_t33_650M_UR50D`, task `score`, `mode=masked`, `wildtype=<per-domain>` |
| image | `protops-model-esm2@sha256:0f9d9a06…6885f`, built from `ddd56fcad993` |
| code | `20a47380f0096358902e107d325bc9057d318e2c-dirty` |
| GPU | T4 (`g4dn.xlarge`, $0.53/h), 1 shard per run, ~52 s each |
| in / out / failed | 37,373 single mutations in / 37,373 scored / 0 failed, 0 missing |
| example | `bin/protops run status RUN-50` · `bin/protops run reproduce RUN-50` |

The exact commands are in [`run.sh`](run.sh); it is idempotent, so re-running it submits nothing new
and re-downloads nothing already present.

## What this shows, honestly

The scoring itself is as clean as this step could have been: every one of the 37,373 mutants scored,
nothing silently dropped, zero item errors.

**One thing looks wrong and should not be smoothed over.** Singles landed at **ρ = +0.407, at the
bottom of the ρ ≈ 0.4–0.6 we predicted**, while the pilot domain alone had suggested +0.641. The
pilot was simply a favourable domain, not a representative one: across the 34, per-domain ρ ranges
from **−0.119 (2MCH) to +0.705 (6IWS)**. The honest reading is that one pilot domain was far too
thin a basis for an expectation, and we should have said so before paying for the other 39.

There is a second reason the pooled number came out low, and this step cannot see it. Pooling 34
domains mixes proteins whose baseline stabilities differ, which costs correlation that has nothing
to do with the model. Step 04 separates the two and finds that **within** a domain the figure is
+0.548 while **between** domains it is −0.030 — so +0.407 is a blend of a real signal and a null
one, and is the wrong number to quote.

## What went wrong

The 6 unscored domains are a **protops finding, not a biology result**. Starting runners in parallel
batches of 8 made every `runner start` block for its full ~4m20s and then fail with
`can't reach the API at <url> to start a runner for RUN-n: The read operation timed out`; the runs
stayed `queued` with no runner. `runner start` holds a blocking HTTP call open for the 4–6 minutes a
cloud VM takes to boot, so eight at once exhaust the API's ability to answer. `BATCH=3` is reliable
and is now the script's default. **No VM leaked** — a runner that did start served its run and
exited. One result download also timed out once (RUN-76) and succeeded on a retry.

Worth a ticket: `runner start` should return as soon as the launcher has accepted the job, leaving
`run wait` to do the waiting; or the API should queue these requests instead of timing out.
