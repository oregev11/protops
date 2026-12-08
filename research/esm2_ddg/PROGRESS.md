# PROGRESS · ESM-2 log-likelihood as a ΔΔG proxy (single point mutations)

**Question:** does the ESM-2 masked-marginal log-likelihood difference between a mutant and its wild
type track measured folding stability (ΔΔG), for **single point mutations**?

**Status:** ✅ done · **last updated:** 2026-12-02

> **Scope.** Single point mutations only. The brief asked for singles *and* doubles and an earlier
> revision covered both; the scope was narrowed by instruction. Every multi-substitution measurement
> is excluded, and each step counts what it drops.

> **Sign convention (read before quoting any number here).** We use **Tsuboyama 2023's own
> definition**: ΔG is the free energy of **unfolding**, so **ΔΔG > 0 = stabilizing**. This is the
> **opposite sign** to the common free-energy-of-*folding* convention used by much of the literature
> and by FoldX/Rosetta-style predictors. Step 01 proved it from the data by three independent checks.
> Across the two conventions a good correlation flips to an equally strong negative one. Full
> statement in [`README.md`](README.md).

## What this is about

Proteins hold their folded shape by a small energy margin; change one amino acid and the margin
shifts by an amount called ΔΔG, measured in kcal/mol. Tsuboyama et al. 2023 measured roughly half a
million of these at once, giving an unusually large and unbiased ground truth. **ESM-2** is a protein
language model that scores how *natural* a sequence looks, trained with no knowledge of stability
whatsoever. We ask whether "looks natural" is a usable stand-in for "is stable". The full plain-words
background is in [`README.md`](README.md).

## The answer in three lines

```
within one protein   rho +0.548 (median of 34 domains)   <- a usable signal
pooled over all 34   rho +0.407                          <- a mixture; don't quote it
between proteins     rho -0.030                          <- no information at all

filter quality: 17 of its top 50 are truly stabilizing (34%) vs a 3.95% base rate = 8.6x
classifier quality: best ROC-AUC 0.702 (destabilizing). Weak.
```

**Use it to shortlist mutations of one protein. Never to compare proteins, never as kcal/mol.**

## Steps done

### `01_data_tsuboyama` — the measured ground truth ✅
Downloaded the paper's processed ΔΔG tables (Zenodo 7992926), filtered them, and **proved** the two
things that could silently invalidate everything later. Numbering: all variants reconstruct exactly
from their mutation labels (**100.000%**). Sign: three independent checks agree that **positive
ΔΔG = stabilizing** (proline is the most destabilizing substitution at −1.76 kcal/mol; 100% of the
authors' own `Stabilizing_mut` flags are positive). Result: **191,984 singles on 181 natural domains**, classed 52.1 / 44.0 / 3.9%. No model involved. → [`step.md`](01_data_tsuboyama/step.md)

**A labelling trap worth remembering:** 15,665 rows carry a two-substitution label whose second half
substitutes a residue for *itself* (`R15Q:T36T`). Those are single mutants. Filtering on label shape
would have discarded all of them.

### `02_pick_domains` — the 40 domains and their sequence files ✅
40 domains, **43,456 distinct single-mutant molecules over 2,431 residues**, length gate 100%, 15,218 repeat measurements of the same molecule
collapsed to the tightest-CI replicate. → [`step.md`](02_pick_domains/step.md)

**Carries the research's main caveat.** The 40 were ranked by **double**-mutant count, from the
original scope. All 181 natural domains clear ≥100 singles, so that gate was a doubles gate too, and
a singles-ranked top 40 would overlap these by **25 of 40**. No confound is detectable at n = 34
(per-domain ρ vs n_singles −0.21, length −0.27, depth −0.04, ΔΔG spread +0.10), but |ρ| < 0.3 cannot
be excluded. Deliberately not fixed: this revision uses existing data.

### The assay's own noise, measured for free
The dataset contains the same physical molecule measured twice, because `F10Q:Y53Y` (whose second
substitution replaces a residue with itself) is the same molecule as `F10Q`. Across **5,807** such
replicate pairs, two independent measurements differ by a median of **0.126** and a mean of
**0.181 kcal/mol** — the assay's noise floor, and a bound on what *any* predictor could achieve here.

### `03_esm2_score` — ESM-2 scoring ✅ (34 of 40 domains)
All 40 submitted; **34 ran and were downloaded**, giving **37,373 scored singles** over 2,074
residues with **zero item errors and zero missing mutants**. → [`step.md`](03_esm2_score/step.md)

**6 domains are missing** (2L9R, 2MA4, 2K2A, 1YP5, 2OCH, 4UZW — RUN-78, 84, 86, 87, 88, 89): they
were submitted but never got a runner because of the API concurrency failure, and the user
chose to proceed on 34 rather than spend the extra ~$0.35. Cost-driven, not result-driven.

### `04_correlation` — the headline, and what it is made of ✅
Pure analysis, nothing spent. → [`step.md`](04_correlation/step.md)

![](04_correlation/plots/summary.png)

**The pooled correlation was answering two questions at once.** Within a domain ρ = +0.548 (median;
+0.482 mean, +0.493 median-centred, +0.477 rank-normalised); between domains, over the 34 domain
means, ρ = **−0.030**. Domain median ΔΔG spans −1.19 to −0.20 kcal/mol, so pooling ranks mutations of
different proteins on an axis the model cannot read. 21 of 34 domains reach +0.50; one is negative
(2MCH — see step 06).

**Monotonicity, stated precisely:** mean measured ΔΔG rises −2.01 → −0.34 kcal/mol across score
deciles; all 9 steps rise in point estimate, **8 of 9 are significant**, and 7→8 is flat
(Δ +0.003, z +0.13). Even the top decile averages −0.34 — still destabilizing.

**A hypothesis, n = 34:** a domain's ρ tracks the spread of ESM-2's own scores in it (ρ = +0.574,
score sd 0.886–4.074). The x axis needs no measurements, so it could flag an untrustworthy domain in
advance. Reported with its n, not as a result.

### `05_classification` — weak classifier, useful filter ✅
Pure analysis, nothing spent. → [`step.md`](05_classification/step.md)

![](05_classification/plots/summary.png)

At ±0.5: destabilizing AUC **0.702** [0.694, 0.705], neutral 0.653, stabilizing 0.640 — weak
everywhere. But top-K precision, the number a user experiences: **17/50 = 34%** [20.9, 47.1] against
a 3.95% base rate (**8.6×**), holding at 33/100 (8.4×) and 109/500 (5.5×).

**top-10 must not be quoted:** 3 mutations, [1.6, 58.4]. The ±1.0 band raises enrichment to 22×
purely because the base rate falls to 1.00%.

### `06_structure` — where on the protein is it wrong? ✅
**RUN-90** (`esmfold generate`, two wild types in one run, T4, ≈$0.05).
→ [`step.md`](06_structure/step.md)

![](06_structure/plots/summary.png)

**It knows where, better than what.** On 3DKM the mean ESM-2 score tracks the mean measured ΔΔG
across its 72 positions at ρ = **+0.770** [0.66, 0.85] — the model agrees about which positions are
sensitive — but the median *within*-position ρ is only **+0.25**, negative at 19 of 70 scorable
positions. Burial check passes (ρ = −0.582 [−0.72, −0.40]).

**A named failure mode.** 2MCH's five worst residues are positions 1–5, **all inside a 7-residue
His-tag** (`HHHHHGS`) — sequence added only for purification, holding up no structure. Measurement:
**−0.06 kcal/mol** (nothing). ESM-2: **−4.18**, defending it as conserved. Drop those 7 residues and
the domain flips: ρ **−0.119 → +0.017**.

**Weaker, n = 2:** the domain ESM-2 fails on is also the one ESMFold cannot fold (2MCH pLDDT 52.7 /
pTM 0.24 vs 3DKM 83.7 / 0.81). A hypothesis only; testing it means folding all 34.

### `07_tags` — strip the tags everywhere ✅
A motif sweep over all 34 wild types found tags in **3 domains**. Dropping every mutation that
touches one removes **304 of 37,373 (0.81%)** and moves pooled ρ by **−0.0016** (+0.4072 → +0.4023) —
inside the CI and in the unhelpful direction. 87.8% of those 304 are measured neutral while ESM-2
scores them −1.60 on average. Per domain it is not one-directional: 2MCH is rescued (−0.112 →
+0.024), 3DKM (+0.641 → +0.597) and 4G3O (+0.522 → +0.482) get slightly worse.
→ [`step.md`](07_tags/step.md)

**Verdict: a local artefact, not a pooled one.** The headline numbers stand; the lesson is to strip
purification tags before scoring any sequence for stability.

### `08_writeup` — the deliverables ✅
[`REPORT.md`](08_writeup/REPORT.md) (short academic report) and
[`plots/abstract_slide.png`](08_writeup/plots/abstract_slide.png) (one-slide abstract, drawn by
[`make_slide_html.py`](08_writeup/make_slide_html.py) from the steps' own JSON so it cannot
drift; the slide itself is [`abstract_slide.html`](08_writeup/plots/abstract_slide.html) and the PNG
is a screenshot of it).
→ [`step.md`](08_writeup/step.md)

## Runs used

`runs: RUN-50 … RUN-77, RUN-79 … RUN-85 (34 esm2 score runs, one per domain), RUN-90 (esmfold, two
wild types). RUN-78, RUN-84, RUN-86, RUN-87, RUN-88, RUN-89 were submitted but never got a runner
(the API concurrency failure) and were not retried.`

Total spend ≈ **$2.05**. Steps 04–08 re-run from committed data with no GPU and no network.

## A correction made during the rewrite

Steps 01 and 02's committed outputs turned out to **predate the parser's no-op fix**, so several
inherited numbers were wrong and have been regenerated from the Zenodo source:

| | stale | corrected |
|---|---|---|
| usable singles (step 01) | 176,319 | **191,984** |
| classes | 49.5 / 46.3 / 4.2% | **52.1 / 44.0 / 3.9%** |
| mean ΔΔG of X→P | −1.71 | **−1.76** |
| molecules in the 40 chosen (step 02) | 43,238 | **43,456** |
| scored 40 ∩ singles-richest 40 | 13 of 40 | **25 of 40** |

The last line matters most: the stale data made the selection caveat look far worse than it is. The
scored domains hold 52,922 singles against 56,272 for a singles-optimal pick — **94%** — so the
inherited selection costs much less than first reported.

## Open issues

- **The domain selection is inherited from the doubles era** (see step 02). The cheap fix — re-rank
  by singles, score the ~27 new domains, ≈$2 — was deliberately not taken.
- ~~**protops finding — the API cannot take 8 concurrent `runner start` calls**~~ — raised as
  **the API concurrency failure**; the cap plus 429/Retry-After landed in an earlier fix.
- **Class imbalance:** stabilizing singles are 3.95% (n = 1,476). Every stabilizing-class claim
  carries wide intervals, and small-K precision is a handful of events — which is why top-K is
  reported with counts and CIs.
- **No baseline.** Nothing here compares `esm2_mm` against FoldX, Rosetta, ThermoMPNN or an
  inverse-folding likelihood, so "weak" and "useful" are statements about it alone.
- **Two open hypotheses**, both under-powered: pLDDT as a trustworthiness flag (n = 2) and
  score-spread as an a-priori confidence signal (n = 34).
