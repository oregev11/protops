# 04 · Does the ESM-2 score track measured ΔΔG?

## What this is about

A **point mutation** swaps one amino acid of a protein for another, written like `A12G` ("the
alanine at position 12 becomes a glycine"). **ΔΔG** is how much that swap changes the protein's
**folding stability** — how firmly it holds its working shape — measured in kilocalories per mole
(**kcal/mol**). In this dataset's convention, proved from the data in step 01, **ΔΔG > 0 means the
mutation makes the protein sturdier**. A **domain** is a small, compact protein that folds on its
own; we have 34 of them.

**ESM-2** is a protein language model: trained on millions of natural protein sequences and nothing
else, it scores how *natural-looking* a sequence is. Its score for a mutation, **`esm2_mm`**, is how
much less (or more) natural the mutant looks than the original. It knows nothing about stability.

**Spearman ρ** is a rank correlation: do two quantities *order* the same things the same way? It is
the right measure here because `esm2_mm` is in log-probability units and ΔΔG is in kcal/mol, so only
the ordering is comparable. ρ = 1 is a perfect ordering, 0 is noise.

The goal of this research is to find out whether ESM-2's "looks natural" score can stand in for a
measured ΔΔG, for **single point mutations**. This is step 4 of 8: step 03 handed over 37,373 single
mutations across 34 domains, each with a measured ΔΔG and an `esm2_mm` score. The goal of this step
is the headline correlation — and, it turned out, the question of what that correlation is actually
made of.

For that purpose we compute Spearman ρ three ways: pooled over every mutation; **within** each
domain separately; and **between** domains, treating each domain as one point. We then sort the
mutations into ten groups by score and look at the mean measured ΔΔG of each, because a correlation
says nothing about *where* along the ranking the information sits.

We expected a pooled ρ somewhere around +0.4 to +0.6, based on published zero-shot results.

## What this step gave

The step results gave a pooled **ρ = +0.407** [+0.398, +0.417] — the bottom of the expected range —
but that number turned out to be the wrong one to quote. Split apart: **within** a domain the median
is **+0.548**, while **between** domains it is **−0.030**. The pooled figure is a mixture of a real
within-protein signal and a null between-protein one.

The ranking is usable along its whole length (mean measured ΔΔG rises −2.01 → −0.34 kcal/mol across
score deciles, 8 of 9 steps significant), though even the top decile is still destabilizing on
average. One caveat: 2MCH has a negative correlation (−0.119), explained in step 06.

## Visual summary

![](plots/summary.png)

```
            what question is being asked                    rho
  ─────────────────────────────────────────────────────────────────
  between   "which PROTEIN tolerates mutation better?"     -0.030   no information
  pooled    both at once                                   +0.407   a mixture
  within    "which MUTATION of this protein is worst?"     +0.548   the real signal
  ─────────────────────────────────────────────────────────────────
  37,373 single mutations · 34 domains · RUN-50 … RUN-85
```

## The plots

### The decomposition, the spread, and the ranking

![](plots/summary.png)

**What it shows:** three views of the same 37,373 single mutations from RUN-50 … RUN-85 (`esm2`,
task `score`, mode `masked`). Left: Spearman ρ asked three ways. Middle: one bar per domain, its
within-domain ρ, sorted. Right: the 37,373 mutations split into ten equal groups by `esm2_mm`, with
the mean measured ΔΔG of each and its 95% interval.

**How to read it:** in the left panel, higher is better and zero means no information. In the
middle, each bar is one protein — red bars are domains below +0.3. On the right, a curve that rises
left to right means the ranking is informative; the interesting question is whether it keeps rising
all the way to decile 10, because that is the end a shortlist is drawn from.

**Takeaway:** the between-domain bar is the finding. ESM-2 carries no usable information about which
*protein* is more mutation-tolerant, so pooling domains dilutes a real signal with a null one. 21 of
34 domains reach +0.50 and only one is negative. The decile curve rises monotonically in point
estimate, but note where it ends: −0.34 kcal/mol, still destabilizing.

### Score against measurement

![](plots/scatter.png)

**What it shows:** every scored single mutation as a hexagonal-binned density — `esm2_mm` on the x
axis, measured ΔΔG on the y axis — from the same 34 runs. Dashed lines are the ±0.5 kcal/mol class
boundaries.

**How to read it:** a perfect predictor would be a tight diagonal band. Width in the y direction at
a given x is the uncertainty you would carry if you used the score as an estimate.

**Takeaway:** the cloud leans the right way and is very wide. This is what ρ = +0.407 looks like: a
real relationship, far too loose to read a stability value off.

### Per domain

![](plots/per_domain.png)

**What it shows:** within-domain ρ for each of the 34 domains, sorted worst to best, against the
pooled figure (dotted) and the median domain (dashed).

**How to read it:** this is the honest answer to "how well will this work on *my* protein?" The
spread matters more than the average, because you usually have one protein and not 34.

**Takeaway:** the range is −0.119 (2MCH) to +0.705 (6IWS), IQR [+0.452, +0.625]. Most domains sit
well above the pooled line. **2MCH** is the only negative one, and step 06 identifies the cause as a
purification tag.

### Monotonicity

![](plots/monotonicity.png)

**What it shows:** mean measured ΔΔG in each decile of the ESM-2 score, with 95% intervals, n ≈ 3,720
per decile.

**How to read it:** each step up is a claim that the ranking carries information at that level. The
error bars say which steps are real.

**Takeaway:** 8 of the 9 steps are significant; deciles 7→8 is flat (Δ +0.003, z = +0.13). So the
ranking improves along essentially its whole length — but it never reaches "stabilizing on average",
which is why the *enrichment* measured in step 05, not this curve, is what makes the score useful.

## Runs and commands

This step submitted **no runs** — it is pure analysis over step 03's outputs, and cost nothing. The
scored mutations it reads come from:

| RUN | model | task | GPU | in / out / failed |
|---|---|---|---|---|
| RUN-50 … RUN-85 (34 runs, one per domain; RUN-78 and RUN-84 absent) | `esm2` | `score` (mode `masked`) | T4 | 37,373 singles scored / 0 failed |

```bash
bash research/esm2_ddg/04_correlation/run.sh     # copies step 03's table in, then analyses
```

`protops run status RUN-50` resolves the first of them and prints its model image and commit.

## Result in words

The expected range was ρ ≈ 0.4–0.6 and the pooled answer landed at its bottom edge, +0.407. The
useful discovery was that this number is a blend of two incompatible questions. Ranking mutations
*within* one protein — which is the only thing anyone actually does — the model reaches +0.548 in the
median domain, and three independent ways of removing between-domain variation agree on roughly that
level (+0.493 median-centred, +0.477 rank-normalised, +0.482 mean per domain). Ranking *proteins* by
how mutable they are, it scores −0.030: nothing.

The practical consequence is a rule, not a caveat: **never pool `esm2_mm` across proteins.** A shared
threshold, a cross-target leaderboard, or any ranking that mixes scaffolds is operating on the half
of the mixture that carries no information.

Two things surprised us. First, the size of the gap — about 0.09 of ρ lost purely to baseline mixing,
which is large enough to change how the score looks in a summary table. Second, the decile curve's
right-hand end: the top decile still averages −0.34 kcal/mol, so "the best mutations ESM-2 can find"
are, on average, mildly destabilizing. That is not a contradiction of the filter result in step 05 —
the top *50* is a much sharper cut than the top *decile* of 3,720 — but it does mean the curve alone
would oversell the score.

An additional observation, offered as a hypothesis because n = 34: a domain's ρ tracks the spread of
ESM-2's own scores within it (ρ = +0.574). The x axis of that relationship needs no measurements at
all, so a narrow score distribution could in principle warn you in advance that the ranking will be
poor on a given protein. Testing it properly needs far more domains than we have.

The next step asks the question the brief actually posed: can the score put a mutation in the right
*class* — stabilizing, neutral or destabilizing?
