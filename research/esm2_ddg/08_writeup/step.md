# 08 · The report and the one-slide abstract

## What this is about

This step produces the two things the commissioning brief asked for as **deliverables**: a short
academic **report**, and a **one-slide abstract** — a single picture that carries the whole result
for someone who will never open the report.

A few names used below. **ΔΔG** is how much a single amino-acid swap changes a protein's folding
stability, in kilocalories per mole (**kcal/mol**); positive means sturdier, in this dataset's
convention (proved from the data in step 01). **ESM-2** is a protein language model that scores how
*natural* a sequence looks, knowing nothing about stability; **`esm2_mm`** is its score for a
mutation. **Spearman ρ** is a rank correlation (does the score *order* mutations the way the
experiment does?), and **ROC-AUC** is the probability that a randomly chosen member of a class
outranks a randomly chosen non-member — 0.5 being a coin flip.

The goal of this research is to find out whether `esm2_mm` can stand in for a measured ΔΔG, for
**single point mutations**. This is step 8 of 8, the last one. Steps 01–03 built and scored the data
(37,373 single mutations, 34 domains, RUN-50 … RUN-85); step 04 produced the correlations and the
decomposition that is the headline; step 05 the classification and top-K numbers; step 06 the
structural picture and the His-tag failure mode (RUN-90); step 07 the tag sweep that closed it.

The goal of this step is to turn all of that into the two deliverables **without re-deriving
anything**. For that purpose `make_slide_html.py` reads the steps' own JSON summaries and writes the
slide from them, so no number is typed into the slide by hand and it cannot drift from the steps.
The slide is **HTML** — one self-contained 1920×1080 page — because that is what gives it real
typography and exact layout; the PNG beside it is a browser screenshot of that same page, not a
second drawing, so the two can never disagree. The report is prose, but every figure it quotes is
traceable to a step, a `data/` file and a `RUN-n`.

We expected this step to be bookkeeping. It was not entirely — see the result below.

## What this step gave

The step results gave the two deliverables — [`REPORT.md`](REPORT.md) (406 lines) and
[`plots/abstract_slide.html`](plots/abstract_slide.html) (1920×1080, with
[`plots/abstract_slide.png`](plots/abstract_slide.png) as its rendered screenshot) — with every
number on the slide read from the steps' JSON at draw time. The sanity check passed: the figures the slide loaded match
steps 04–07 exactly (pooled ρ +0.407, within +0.548, between −0.030, top-50 17/50 = 34%).

The caveat is that writing it up changed what the research *says*. The pooled correlation turned out
to be the wrong headline, and three claims had to be stated more weakly than the earlier draft had
them. Both are described below.

## Visual summary

![](plots/abstract_slide.png)

```
  steps 04-07 JSON ──► make_slide_html.py ──► plots/abstract_slide.html  (nothing typed by hand)
                                                        │
                                            browser screenshot (run.sh step 3)
                                                        ▼
                                               plots/abstract_slide.png   (what markdown embeds)

  steps 04-07      ──► REPORT.md                                          (prose, every number cited)

  five panels:  1 within vs between   2 the decile curve   3 top-K enrichment
                4 the His-tag failure mode                 5 the verdict
```

## The one plot

![](plots/abstract_slide.png)

**What it shows:** the whole research on one 16:9 slide. The header strip gives the scale (37,373
single mutations, 34 natural domains, ESM-2 650M, zero structures used) and the sign convention.
Panel ① is the decomposition — between-domain ρ, pooled ρ, within-domain ρ. Panel ② is mean measured
ΔΔG by decile of the score, with 95% intervals. Panel ③ is top-K precision for stabilizing mutations
against the base rate, with intervals and enrichments. Panel ④ is the His-tag failure mode from steps
06–07. Panel ⑤ is the verdict. All of it derives from RUN-50 … RUN-85 (`esm2 score`) and RUN-90
(`esmfold`).

**How to read it:** read panels ① → ③ as one argument. ① says which question the score can answer
(within a protein, not between). ② says the ranking is informative along its whole length. ③ says
what that is worth in practice — the only panel that describes an action a user takes.

**Takeaway:** the slide is built to argue, not merely to report. Panel ③ is the hero rather than ②
on purpose: a decile curve ending at −0.34 kcal/mol invites the reader to think the head of the
ranking is good, when what makes the score useful is the *enrichment* there. For the same reason
top-10 is absent from the slide entirely — it is three mutations with a 1.6–58.4% interval.

## Runs and commands

This step submitted **no runs** and spent nothing. It consumes the outputs of:

| RUN | model | task | GPU | role here |
|---|---|---|---|---|
| RUN-50 … RUN-85 (34 runs; RUN-78, RUN-84 absent) | `esm2` | `score` (mode `masked`) | T4 | every correlation, class and top-K number |
| RUN-90 | `esmfold` | `generate` | T4 | the two structures and the per-position figures |

```bash
bash research/esm2_ddg/08_writeup/run.sh    # copies the steps' summaries in, rewrites the slide
xdg-open research/esm2_ddg/08_writeup/plots/abstract_slide.html   # the slide itself
```

`protops run status RUN-90` resolves that run and prints its model image and commit.

## Result in words

Most of this step was assembly, and the mechanical part worked: because the slide reads the steps'
JSON rather than hard-coded values, re-running steps 04–07 and then this one propagates every change
automatically. That is the property worth keeping — the previous version of this research had a
report and a slide that could each drift from the steps independently.

Two things were not assembly.

**The headline changed.** The earlier draft led with the pooled ρ = +0.407 and printed the per-domain
median +0.548 a few lines later without explaining the gap. Writing the report forced the question,
and the answer — between-domain ρ = −0.030 — turned a mediocre number into a usable rule: the score
ranks mutations inside a protein and carries nothing between proteins, so never pool it across
scaffolds. A reader of the old framing would both undersell the score where it works and oversell it
where it does not.

**Three claims had to be weakened.** Writing them down at the precision the data supports changed
them: "monotone across all ten deciles" became "8 of 9 steps significant, flat at 7→8, and the top
decile is still destabilizing"; the top-K table gained counts and intervals, with an explicit
instruction not to quote top-10; and the domain-selection caveat moved from a footnote to §2, stated
as "no association detectable at n = 34" rather than "not a bias", because at 34 domains a confound
of |ρ| < 0.3 cannot be excluded.

One internal contradiction was caught and fixed here rather than shipped: the 3DKM per-position and
per-mutation correlations quoted in step 06 (+0.770, +0.641) are **tag-inclusive**, while conclusion
5 of the report tells the reader to strip tags. The report now gives the tag-free pair (+0.730,
+0.597) alongside them and says which is which.

What the research does **not** deliver is a comparison. There is no FoldX, Rosetta, ThermoMPNN or
inverse-folding baseline here, so every verdict — "weak classifier", "useful filter" — is a statement
about `esm2_mm` on its own terms and not a ranking against alternatives. That, and the domain
selection inherited from the doubles era, are the two things a follow-up should fix first.
