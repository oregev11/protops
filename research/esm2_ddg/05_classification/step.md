# 05 · Can ESM-2 tell the three classes apart?

## What this is about

**ΔΔG** is how much a single amino-acid swap changes a protein's **folding stability**, in
kilocalories per mole (**kcal/mol**); in this dataset's convention, proved from the data in step 01,
**positive means the mutation makes the protein sturdier**. The brief asks for mutations to be sorted
into three **classes** using a threshold: **stabilizing** (ΔΔG > +0.5), **neutral** (|ΔΔG| < 0.5) and
**destabilizing** (ΔΔG < −0.5). We also report a ±1.0 band as a sensitivity check, so a reader can
see which conclusions depend on where the line was drawn.

**ESM-2** is a protein language model that scores how *natural* a sequence looks, knowing nothing
about stability; **`esm2_mm`** is its score for a mutation.

**ROC-AUC** answers: given one mutation from a class and one from outside it, how often does the
score rank them in the right order? 0.5 is a coin flip, 1.0 is perfect. It is used here instead of
accuracy because the classes are badly imbalanced — only 3.95% of single mutations are stabilizing,
so a model that always answered "destabilizing" would score 55% accuracy while being useless.

**Top-K precision** answers something narrower and more practical: of the K mutations the model likes
most, how many are truly stabilizing? That is what a protein engineer consumes — rank the candidates,
take the best handful, make them — and it is reported against the **base rate**, because beating the
base rate is the only thing that counts as useful.

The goal of this research is to find out whether ESM-2's score can stand in for a measured ΔΔG, for
**single point mutations**. This is step 5 of 8: step 04 found the score ranks mutations within a
protein at ρ ≈ +0.54, and carries no information between proteins. The goal of this step is the
question the brief posed directly — can it assign the right class?

For that purpose we compute one-vs-rest ROC-AUC for each of the three classes at both bands, and
top-K precision with counts and confidence intervals. We expected the destabilizing class to be
easiest (most mutations are destabilizing, and the model should find them unnatural) and the
stabilizing class hardest.

## What this step gave

The step results gave **weak classification everywhere**: at ±0.5, destabilizing **AUC 0.702**
[0.694, 0.705], neutral 0.653, stabilizing 0.640. That matches the expectation about which class is
easiest, and it means the score cannot be used to label mutations.

But as a **filter** it is useful: of the 50 mutations ESM-2 likes most, **17 are truly stabilizing
(34%)** [20.9, 47.1] against a **3.95%** base rate — an **8.6× enrichment**, holding at 8.4× over the
top 100. The caveat is about small K: the top-10 figure is **3 mutations** and spans 1.6–58.4%, so it
must not be quoted.

## Visual summary

![](plots/summary.png)

```
  as a CLASSIFIER                      as a FILTER (what a user does)
  ─────────────────────────            ───────────────────────────────────────
  destabilizing  AUC 0.702             top  50:  17/50 = 34.0%   8.6x base rate
  neutral        AUC 0.653             top 100:  33/100 = 33.0%  8.4x
  stabilizing    AUC 0.640             top 500: 109/500 = 21.8%  5.5x
  (0.5 = coin flip)                    base rate 3.95%  ·  top-10 = 3 mutations, do not quote
```

## The plots

### Weak classifier, useful filter

![](plots/summary.png)

**What it shows:** left, one-vs-rest ROC-AUC for each class at the ±0.5 band; right, top-K precision
for the stabilizing class with 95% intervals and the counts above each bar. Both from the 37,373
single mutations of RUN-50 … RUN-85 (`esm2`, `score`, mode `masked`).

**How to read it:** on the left, 0.5 is the dashed coin-flip line — distance above it is the signal.
On the right, the dashed red line is the base rate; a bar above it means the ranking concentrates
stabilizing mutations at its head. The error bars matter more than the bar heights at small K.

**Takeaway:** the two panels disagree in a way that is the real result. By AUC the score is barely
worth having. By top-K it is worth a lot — because AUC averages over the whole ranking while a
shortlist only ever reads the head.

### AUC per class, both bands

![](plots/auc_by_class.png)

**What it shows:** the three AUCs at ±0.5 (solid) and ±1.0 (faded), with bootstrap intervals.

**How to read it:** if a bar moves a lot between bands, that class's result depends on where the
threshold was drawn.

**Takeaway:** the picture is stable. Destabilizing is best at both bands; the neutral class is
hardest, as it must be — it sits *between* the other two on the ΔΔG axis, so no single threshold on a
one-dimensional score can isolate it. (It is scored here by closeness to the median neutral score,
not by a direction.)

### The ROC curves behind the AUCs

![](plots/roc_curves.png)

**What it shows:** the full trade-off between true and false positives for each class at ±0.5.

**How to read it:** the diagonal is a coin flip; area above it is skill.

**Takeaway:** all three curves hug the diagonal. There is no threshold anywhere on this score that
produces a good classifier for any class.

### Why the AUCs are what they are

![](plots/score_by_class.png)

**What it shows:** the distribution of `esm2_mm` for each class, with class medians dotted.

**How to read it:** separated distributions would mean a usable classifier; overlapping ones mean a
weak one, however the threshold is chosen.

**Takeaway:** the medians are ordered correctly — destabilizing lowest, stabilizing highest — but the
distributions overlap heavily. The ordering is real; the separation is not.

### The operational number

![](plots/top_k_precision.png)

**What it shows:** top-K precision for the stabilizing class at K = 10, 50, 100, 500, 1000, with
counts, enrichments and 95% intervals, against the 3.95% base rate.

**How to read it:** compare the *lower* end of each interval with the base rate. If the lower bound
clears it, the enrichment survives the uncertainty.

**Takeaway:** top-50 and top-100 carry the weight — lower bounds 20.9% and 23.8%, both far above
3.95%. Top-10's interval is enormous (1.6–58.4% on three mutations) and the bar should be read as
decoration, not evidence.

## Runs and commands

This step submitted **no runs** — pure analysis over step 03's outputs, nothing spent.

| RUN | model | task | GPU | in / out / failed |
|---|---|---|---|---|
| RUN-50 … RUN-85 (34 runs; RUN-78, RUN-84 absent) | `esm2` | `score` (mode `masked`) | T4 | 37,373 singles / 0 failed |

```bash
bash research/esm2_ddg/05_classification/run.sh
```

## Result in words

The expectation held on which class is easiest and was right about the overall level being modest,
but the interesting result is the disagreement between the two measures. ROC-AUC says this score is
close to useless for labelling mutations: 0.702 on the class it finds easiest, 0.640 on the class
anyone actually wants. Top-K precision says it is a good filter: a shortlist of 50 drawn from the
head of its ranking is one in three right, when the background rate is one in twenty-five.

Both are true, and they are not in conflict. AUC is an average over the whole ranking; a designer
reads only the top of it. A score can be mediocre everywhere and still concentrate the good cases at
its head, which is exactly what this one does.

The caution we added deliberately in this revision is on the small-K figures. "30% of the top 10" is
three mutations, and its interval runs from 1.6% to 58.4% — a number that reads like a measured rate
but is barely distinguishable from chance. The step now reports hits-out-of-K and a confidence
interval everywhere, and the figures draw the intervals, so the weakness is visible rather than
buried in a footnote.

The ±1.0 sensitivity check behaves exactly as arithmetic predicts and is worth stating so nobody
misreads it as a better result: enrichment rises to 22× at top-50 because the base rate falls to
1.00%, not because the model improves.

For the research question this settles the classification half: `esm2_mm` should be used to
**shortlist**, never to **label**. The next step goes looking for where on the protein it goes wrong.
