# Can ESM-2 sequence likelihood stand in for a measured ΔΔG?

### A short report on **single point mutations**, against 37,373 proteolysis measurements

**Platform:** protops · **Data:** Tsuboyama et al. 2023 ·
**Model:** ESM-2 650M masked marginals (`esm2_mm`) · **Date:** 2026-12-02

> **Scope.** This report covers **single point mutations only**. The commissioning brief
> ([`../BRIEF.md`](../BRIEF.md)) asked for single *and* double mutations; the scope was narrowed to
> singles by instruction after the first round of work. Every multi-substitution measurement is
> excluded from every number here, and the exclusion is counted in each step rather than implied.

> **Sign convention, stated once and used everywhere.** We use the source paper's definition: ΔG is
> the free energy of **unfolding**, so **ΔΔG > 0 = stabilizing**. This is the *opposite* sign to the
> common free-energy-of-folding convention used by FoldX- and Rosetta-style predictors. Comparing a
> number here with one from a tool using the other convention turns a good correlation into an
> equally strong negative one. Step 01 proved the convention from the data itself — three
> independent checks, all agreeing.

![](plots/abstract_slide.png)

---

## Abstract

Predicting the change in protein folding stability caused by a mutation (ΔΔG) is expensive to
measure and valuable to predict. Protein language models offer a tempting shortcut: they score how
*natural* a sequence looks, need no structure, and cost almost nothing to run. We tested whether the
ESM-2 masked-marginal log-likelihood difference between a mutant and its wild type tracks measured
ΔΔG, using **37,373 single point mutations across 34 small natural protein domains** from the
Tsuboyama et al. 2023 mega-scale proteolysis dataset.

Pooled over all domains the correlation is modest — Spearman ρ = **+0.407** [+0.398, +0.417]. That
number, however, answers two different questions at once and is the wrong one to quote. Decomposed:
ESM-2 orders the mutations **within** a protein at ρ = **+0.548** in the median domain (+0.482 mean;
+0.493 after centring each domain; +0.477 after rank-normalising), and carries **no detectable
information about which protein is more mutation-tolerant** — the **between**-domain correlation,
over 34 domain means, is **−0.030**. The pooled figure is a mixture of a real within-protein signal
and a null between-protein one. The practical rule follows directly: **rank mutations within one
scaffold; never use this score to compare scaffolds.**

As a three-class classifier it is weak everywhere (best ROC-AUC **0.702**, on destabilizing; neutral
0.653, stabilizing 0.640). As a *filter* it is genuinely useful: of the 50 mutations it likes most,
**17 are truly stabilizing — 34%** [20.9, 47.1] against a 3.95% base rate, an **8.6×** enrichment,
holding at 8.4× over the top 100. The ranking improves along its whole length (mean measured ΔΔG
rises −2.01 → −0.34 kcal/mol across score deciles, 8 of 9 steps significant), though even its top
decile is destabilizing on average.

One named, mechanistic failure mode emerged. In 2MCH, the only domain with a negative correlation
(ρ = −0.119), the five residues ESM-2 is most wrong about are all inside a seven-residue **His-tag**
— laboratory sequence that holds up no structure. The measurement is indifferent to it
(−0.06 kcal/mol); ESM-2 scores it −4.18, defending it as conserved. Removing those residues flips
the domain to ρ = **+0.024**. Only 3 of 34 domains carry such a tag, so the pooled figure barely
moves (Δρ = −0.0016), but the lesson is general: **strip purification tags before scoring a sequence
for stability.**

**Conclusion:** `esm2_mm` is a legitimate cheap filter for shortlisting single mutations of one
protein. It is not a ΔΔG predictor, and it must not be used to compare proteins.

---

## 1. Introduction

A protein holds its folded shape by a modest energy margin. **ΔΔG** is how much that margin changes
when one amino acid is swapped for another, in kcal/mol. Predicting it well is how one reasons about
which human genetic variants break a protein, and how one engineers an enzyme or antibody that
survives heat and storage.

**ESM-2** (Lin et al. 2023) is a protein language model trained on tens of millions of natural
sequences with no structural and no stability information at all. It learns which amino acid belongs
at a position given the rest of the chain — the same objective as a text model filling in a blank
word — and so scores how *natural* a sequence looks. The question is whether "looks like a real
protein" happens to imply "is stably folded".

protops already ranks candidate mutations by model scores in its design work, and `esm2_mm` is the
cheapest score it has: sequence only, no structure, pennies per domain. If it tracks measured
stability, a great deal of expensive computation can be skipped. This report attaches real
measurements to that assumption.

## 2. Data

**Source.** Tsuboyama et al. 2023, *Mega-scale experimental analysis of protein folding stability in
biology and design*, Nature **620**, 434–444
([doi:10.1038/s41586-023-06328-6](https://doi.org/10.1038/s41586-023-06328-6)), processed tables from
Zenodo record 7992926. The method is proteolysis: a protease can only chop a protein that is
unfolded, so the amount of protease a variant survives reports how stably it folds. DNA barcoding
reads out the whole library at once, which is why one study produced roughly half a million ΔΔG
values where the preceding decades produced a few thousand.

**Filtering** (step [01](../01_data_tsuboyama/step.md)). Natural PDB-identified domains only, pure
substitutions only, a measurable ΔΔG, a confidence interval narrower than 0.5 kcal/mol, and a true
wild-type reference rather than a pre-mutated background. The result is **191,984 single mutations
over 181 natural domains**, classed 52.1% destabilizing / 44.0% neutral / 3.9% stabilizing.

**Two things were proved rather than assumed.** Every variant reconstructs exactly from its mutation
label against the wild-type sequence (**100.000%**), so our residue numbering matches the paper's.
And the sign convention was established by three independent checks: proline is the most
destabilizing substitution (mean −1.76 kcal/mol), glycine second, and **100%** of the authors' own
`Stabilizing_mut` flags fall above zero.

**A labelling trap worth naming.** 15,665 rows carry a two-substitution label such as `R15Q:T36T`
whose second half substitutes a residue for *itself*. Those molecules are single mutants. A
singles-only study that filtered on label shape would have discarded all 15,665; the parser
classifies by what actually changes ([`../tsuboyama.py`](../tsuboyama.py), trap 5).

**Selection, and its one real caveat** (step [02](../02_pick_domains/step.md)). 40 domains were
chosen and 34 scored. **They were ranked by *double*-mutant count**, because the research originally
covered doubles. For a singles-only study that criterion is irrelevant: all 181 natural domains clear
≥100 singles, so the qualifying gate was a doubles gate too, and a singles-ranked top 40 would have
overlapped the chosen 40 by **25 of 40**.

This is a legacy of the original scope rather than a thumb on the scale: the ranking was on
measurement *count*, never on performance. We checked the obvious confounds across the 34 domains and
found none significant — per-domain ρ against domain size (−0.21), length (−0.27), mutational depth
(−0.04), ΔΔG spread (+0.10) — and the ranking variable itself is uncorrelated with those candidates.
But at n = 34 that is a weak test: **a confound of |ρ| < 0.3 cannot be excluded**, and the honest
statement is "no association detectable", not "no bias". Re-selecting singles-rich domains and
re-scoring would cost about $2 of GPU time and was not done, because the instruction for this
revision was to use existing data.

**How good could any predictor be? The assay answers that itself.** The table contains the same
physical molecule measured more than once, because a mutant labelled `F10Q:Y53Y` — whose second
substitution replaces a residue with itself — is the same molecule as `F10Q`. Across **5,807** such
replicate pairs in the scored set, two independent measurements of an identical molecule differ by a
median of **0.126** and a mean of **0.181 kcal/mol**. That is the assay's own noise floor, and it
bounds what *any* predictor could achieve against this ground truth — a useful thing to hold beside
the correlations below, and free, because it needs no model at all.

**Classes.** Following the brief, mutations are classed with a **±0.5 kcal/mol** neutral band
(stabilizing > +0.5, neutral within, destabilizing < −0.5), with **±1.0** reported as a sensitivity
check. In the 37,373 scored singles the classes are **55.1% destabilizing, 40.9% neutral, 3.95%
stabilizing** (1,476). Accuracy is therefore not a usable metric; rank measures and top-K precision
are.

## 3. Methods

**The score.** Masked marginals (Meier et al. 2021): each position of the wild-type sequence is
masked in turn and the model asked what belongs there, giving a probability for all 20 amino acids at
that position. A mutation scores

```
esm2_mm(mutation) = log P(mutant residue | masked context) − log P(wild-type residue | masked context)
```

Negative means ESM-2 finds the mutant less natural than the wild type. We used the 650M-parameter
checkpoint `facebook/esm2_t33_650M_UR50D`, sequence only, no structure. The brief asked for "marginal
likelihood mode"; masked marginals is the standard form of that method and what protops' `esm2` model
implements.

**Execution** (step [03](../03_esm2_score/step.md)). One protops run per domain, 40 submitted;
**34 succeeded** (RUN-50 … RUN-85) and six never got a runner because of a concurrency failure in the
API (an API concurrency failure) and were not retried — a cost decision of about $0.35, not a
result-driven one. The 34 runs scored their mutations over 2,074 residues with **zero item errors and
zero missing mutants**, for roughly $2 of GPU time. Every number here therefore covers 34 of the 40
selected domains.

**Statistics.** Spearman ρ (rank correlation — the right measure, since `esm2_mm` is in
log-probability units and ΔΔG in kcal/mol), Pearson r alongside, ROC-AUC per class, and top-K
precision with intervals. Confidence intervals are bootstrap 95% intervals except on top-K, which
uses the normal approximation to the binomial. The statistics are implemented on numpy in
[`../ddg_stats.py`](../ddg_stats.py) and cross-checked against scipy and scikit-learn by that file's
own self-tests, so the headline numbers do not rest on a hand-rolled estimator.

## 4. Results

### 4.1 The pooled correlation answers two questions at once (step [04](../04_correlation/step.md))

| | ρ | 95% CI |
|---|---:|---|
| Pooled over 37,373 singles in 34 domains | **+0.407** | [+0.395, +0.413] |
| Pooled after centring each domain on its median | +0.493 | [+0.482, +0.499] |
| Pooled after rank-normalising within each domain | +0.477 | — |
| **Within** a domain — median of 34 | **+0.548** | IQR [+0.452, +0.625] |
| **Within** a domain — mean of 34 | +0.482 | — |
| **Between** domains — 34 domain means | **−0.030** | — |

Pearson r pooled is +0.437.

```
   ρ        -0.1      0      +0.2     +0.4     +0.6
            |---------|--------|--------|--------|
 between    ▓▓▌                                      -0.030   no information
 pooled              ░░░░░░░░░░░░░░░░░░░             +0.407   the mixture
 within              ████████████████████████        +0.548   the real signal
```

A domain's median measured ΔΔG spans −1.19 to −0.20 kcal/mol across the 34, so pooling ranks
mutations of *different* proteins against each other on an axis the model cannot read. Removing that
between-domain variation — by centring, by rank-normalising, or by simply working one domain at a
time — recovers about 0.09 of ρ, and the three routes agree (+0.493, +0.477, +0.482 mean), which is
what one expects if baseline mixing is the whole explanation.

**21 of 34 domains reach ρ ≥ +0.50**, and only one is negative: 2MCH, at −0.119, which §4.3 explains.
The best is 6IWS at +0.706.

**Monotonicity is the practical form of the question.** Sorting mutations into ten equal groups by
score, the mean measured ΔΔG rises from **−2.01 to −0.34 kcal/mol** end to end. All nine steps rise
in point estimate and **eight of nine are significant**; the exception is deciles 7→8 (Δ +0.002,
z = +0.09), which is flat. The ranking is therefore usable along its whole length — but note that
even the top decile averages −0.34 kcal/mol, i.e. still destabilizing. The score sorts mutations by
how bad they are; it does not find good ones *on average* anywhere.

### 4.2 Weak classifier, useful filter (step [05](../05_classification/step.md))

At the ±0.5 kcal/mol band:

| Class | n | base rate | ROC-AUC | 95% CI |
|---|---:|---:|---:|---|
| destabilizing | 20,611 | 55.1% | **0.702** | [0.694, 0.705] |
| neutral | 15,286 | 40.9% | 0.653 | [0.645, 0.656] |
| stabilizing | 1,476 | 3.95% | 0.640 | [0.625, 0.655] |

As a three-class classifier ESM-2 is weak everywhere. The neutral class is hardest, as it must be: it
lies *between* the other two on the ΔΔG axis, so no single threshold on a one-dimensional score can
isolate it (it is scored here by closeness to the neutral median rather than by a direction).

**Top-K precision is the number a user experiences**, and it is reported with counts and intervals
because at small K it is a handful of events:

| Of the mutations ESM-2 likes most | hits | precision | 95% CI | enrichment |
|---|---:|---:|---|---:|
| top 10 | 3/10 | 30.0% | [1.6, 58.4] | 7.6× |
| **top 50** | **17/50** | **34.0%** | [20.9, 47.1] | **8.6×** |
| top 100 | 33/100 | 33.0% | [23.8, 42.2] | 8.4× |
| top 500 | 109/500 | 21.8% | [18.2, 25.4] | 5.5× |

A shortlist drawn from the head of the ranking is **one in three right** against a 4% base rate. The
top-50 and top-100 figures carry the weight — their lower bounds (20.9% and 23.8%) remain far above
the base rate — while **top-10 should not be quoted**: three mutations, spanning 1.6% to 58.4%.

Moving the band to ±1.0 changes the picture only as arithmetic predicts: enrichment rises to 22× at
top 50 because the base rate falls to 1.00%, not because the model behaves better.

### 4.3 Where it goes wrong on the protein, and a named artefact (steps [06](../06_structure/step.md), [07](../07_tags/step.md))

Two domains were folded with ESMFold (**RUN-90**) and coloured by measured effect and by ESM-2 error:
the best-behaved (**3DKM**, ρ = +0.641) and the one failing domain (**2MCH**, ρ = −0.119), so that
any pattern has a control.

**The signal is positional, not substitutional.** On 3DKM, across its 72 residue positions, the mean
ESM-2 score tracks the mean measured ΔΔG at ρ = **+0.770** (Fisher 95% CI ≈ [0.66, 0.85]): the model
agrees with the experiment about *which positions of the protein are the sensitive ones*. But asked
which of the 19 possible substitutions at a given position is worst, the median within-position ρ is
only **+0.25**, and it is negative at 19 of 70 scorable positions. ESM-2 knows where a protein is
fragile much better than it knows what to put there. The burial check passes on the reliable
structure (ρ = −0.582 [−0.72, −0.40]: buried residues are the fragile ones, as they should be).

**The failure mode.** On 2MCH the five residues ESM-2 is most wrong about are positions 1–5, all
inside a seven-residue **His-tag** (`HHHHHGS`) — sequence added so the protein can be pulled out on a
nickel column, holding up no structure at all. The measurement says mutating it changes stability by
**−0.06 kcal/mol** (nothing). ESM-2 scores it **−4.18**, defending it as conserved, because `HHHHH`
is one of the most recognisable motifs in its training data. The model is behaving exactly as
trained, on sequence that should never have been scored for stability. Removing those seven residues
moves 2MCH from ρ = −0.119 to **+0.024**: ESM-2 is not *backwards* there, it is uninformative plus
one artefact.

**Step 07 closed this line and found it immaterial in aggregate.** A motif sweep over all 34 wild
types found tags in **3 domains** (2MCH's His-tag, 3DKM's and 4G3O's TEV-protease remnants). Dropping
every mutation that touches one removes **304 of 37,373 (0.81%)** and moves the pooled correlation by
**−0.0016** (+0.4072 → +0.4023) — inside the confidence interval, and in the unhelpful direction. Of
those 304 tag mutations, **87.8% are measured neutral** while ESM-2 scores them −1.60 on average. Per
domain the effect is not one-directional: 2MCH is rescued, while 3DKM (+0.641 → +0.597) and 4G3O
(+0.522 → +0.458) get slightly worse.

> **Note on which 3DKM numbers are quoted.** The per-position +0.770 and per-mutation +0.641 above
> are tag-*inclusive*. Tag-free they are +0.730 and +0.597. Both are given because the report
> recommends stripping tags; the headline conclusions use the pooled figures, which move by −0.0016.

A second, weaker observation (**n = 2, a hypothesis only**): the domain ESM-2 fails on is also the one
ESMFold cannot fold (2MCH pLDDT 52.7 / pTM 0.24 vs 3DKM 83.7 / 0.81). Both share the same language
model, so pLDDT might flag sequences whose ESM-2 ΔΔG scores are untrustworthy. Testing it means
folding all 34 domains and correlating pLDDT against per-domain ρ. It was not done.

### 4.4 A label-free confidence signal (hypothesis, n = 34)

A domain's ρ tracks **the spread of ESM-2's own scores within that domain**: Spearman **+0.574**
across the 34 domains, with per-domain score standard deviations ranging 0.886 to 4.074. A domain
where the model's scores are bunched together is a domain where its ranking is poor.

This is interesting because the x axis needs **no measurements at all** — it is computable from the
model before any experiment — so it could in principle flag an untrustworthy domain in advance. At
n = 34 it is a hypothesis with a wide interval, not a result, and it is reported as such.

## 5. Discussion

**`esm2_mm` earns its place as a filter and not as a predictor.** Within a protein, ρ ≈ 0.48–0.54 is
a real signal, and the top-50 enrichment of 8.6× is operationally useful: shortlisting candidates for
an expensive method, it would save most of the work. But AUC 0.702 on its easiest class means the
score cannot be reported as an estimate of stability, and its units are not kcal/mol in any calibrated
sense.

**The pooled number was the wrong headline.** The decomposition in §4.1 is this report's main
analytical contribution, and it changes the advice rather than just refining it. A reader who takes
+0.407 at face value will both *undersell* the score where it works (inside one scaffold) and
*oversell* it where it does not (comparing scaffolds, where it carries nothing at all). Any workflow
that pools model scores across proteins — a cross-target leaderboard, a shared threshold — is
building on the null half of that mixture.

**What to improve.** Two directions are suggested by the data rather than by taste. The
position-versus-substitution split (§4.3) says the weak link is *which amino acid*, not *where*, so a
method with better per-substitution resolution — a supervised ΔΔG head, a structure-aware model, an
inverse-folding likelihood — attacks the actual limit. And the score-spread signal (§4.4), if it
survives a larger domain set, would let a pipeline decline to answer on domains where it is unreliable
instead of answering badly.

**For protops specifically:** ranking candidate single mutations of one protein by `esm2_mm` is
supported by this evidence as a cheap pre-filter. Comparing `esm2_mm` across different proteins is
not supported and should be prevented. Any scoring path should strip purification tags first.

## 6. Limitations — what this work does not establish

- **The domains were selected by a criterion irrelevant to this report** (double-mutant count; see
  §2). No confound was detectable at n = 34, but |ρ| < 0.3 cannot be excluded, and a singles-ranked
  set would have overlapped by 25 of 40, with 56,272 singles against our 52,922.
- **34 of 40 domains.** Six were selected but never scored (an API concurrency failure); a
  cost decision, not a result-driven one, but no number here covers them.
- **One model, one scoring mode, one checkpoint.** ESM-2 650M with masked marginals. No
  wild-type-marginal or pseudo-likelihood variant, no larger ESM-2, no inverse-folding baseline, and
  **no structure-based predictor (FoldX, Rosetta, ThermoMPNN) for comparison** — so this report says
  what `esm2_mm` does, not how it ranks against alternatives.
- **One dataset, one experimental method, one protein-size regime.** Small domains ≤72 residues
  measured by proteolysis. Nothing here transfers automatically to large multi-domain proteins or to
  other stability assays.
- **Class imbalance.** Stabilizing singles are 3.95% of the set (n = 1,476), so every
  stabilizing-class claim carries wide intervals and small-K precision is a handful of events.
- **Single substitutions only.** Nothing here speaks to double or higher-order mutants, which were
  removed from this revision by instruction. Masked marginals score substitutions independently, so a
  multi-mutant's score is the sum of its singles — whether that is adequate is simply not tested here.
- **One molecule, one row — but it took a fix to get there.** A label like `F10Q:Y53Y` names the
  same molecule as `F10Q`, because its second substitution replaces a residue with itself. Keying
  de-duplication on the *label* rather than the molecule would have let both through and counted one
  molecule twice with two different measured ΔΔG values. Step 02 now keys on the effective
  substitution set and collapses **15,218** such repeats, leaving 37,373 distinct molecules. An
  earlier revision of this research did not, and reported 37,202 mutations with a pooled ρ of
  +0.4040 against the +0.4072 here.
- **The tag calls are motif regexes on sequence**, not the paper's construct metadata, so an unusual
  tag could have been missed.
- **The pLDDT hypothesis is n = 2** and the score-spread hypothesis is n = 34; neither is a result.
  2MCH's burial statistic must not be quoted at all — its predicted geometry is untrustworthy
  (pLDDT 52.7).
- **Not a floor artefact, checked:** only 15 of 37,373 singles fall below −5.0 kcal/mol and none
  pile up at a limit, so the measurement's dynamic range does not truncate this distribution.
  (Excluding the severe tail *lowers* ρ, as range restriction predicts.)
- **Nothing here was validated in a wet lab**, and no design made on these conclusions has been
  tested.

## 7. Conclusions

1. **Within one protein: a usable signal.** ρ = +0.548 in the median domain (+0.482 mean), 21 of 34
   domains at or above +0.50, and a ranking that improves along its whole length.
2. **Between proteins: nothing.** ρ = −0.030 over 34 domain means. The widely-quotable pooled
   +0.407 is a mixture of these two and should not be used as either.
3. **A filter, not a predictor.** Best ROC-AUC 0.702; but 17 of its top 50 are truly stabilizing
   against a 3.95% base rate (8.6×, holding at 8.4× over the top 100). Use it to shortlist; do not
   read it as a stability estimate.
4. **It knows where, better than what.** Per-position agreement ρ = +0.770 on the reliable
   structure; median within-position ρ only +0.27. The weak link is the choice of substitution.
5. **Strip purification tags before scoring.** ESM-2 defends them as natural while the measurement
   is indifferent — a named, mechanistic failure mode, immaterial in aggregate here (Δρ = −0.0016)
   but capable of inverting a single domain's result.

## 8. Reproducing this

Every figure traces to an `analyze.py`, a `data/` file, a `RUN-n` and a command in a `run.sh`. The
runs remain in protops-db: `protops run status RUN-n` gives the model image and commit,
`protops run result RUN-n` the outputs, and `protops run reproduce RUN-n` repeats one exactly.

| Step | What | Runs | Cost |
|---|---|---|---|
| [01](../01_data_tsuboyama/step.md) | ground-truth ΔΔG; numbering and sign proved | — | — |
| [02](../02_pick_domains/step.md) | the 40 domains and their FASTAs | — | — |
| [03](../03_esm2_score/step.md) | `esm2 score`, one run per domain | RUN-50 … RUN-85 (34 ok) | ≈ $2 |
| [04](../04_correlation/step.md) | correlation, the within/between decomposition | — | — |
| [05](../05_classification/step.md) | three-class AUCs, top-K precision | — | — |
| [06](../06_structure/step.md) | two domains folded and coloured | RUN-90 (`esmfold`) | ≈ $0.05 |
| [07](../07_tags/step.md) | purification-tag sweep (null in aggregate) | — | — |
| [08](step.md) | this report and the one-slide abstract | — | — |

```bash
bash research/esm2_ddg/04_correlation/run.sh   # each step stands alone
bash research/esm2_ddg/08_writeup/run.sh       # regenerates the slide from the steps' numbers
```

Steps 04–08 re-run from committed data with no GPU and no network. Steps 01–02 re-read the 1 GB
Zenodo table, which `01/run.sh` downloads.

The one-slide abstract (deliverable 2 of the brief) is
[`plots/abstract_slide.html`](plots/abstract_slide.html) — a self-contained 1920×1080 page, best
opened in a browser — generated by [`make_slide_html.py`](make_slide_html.py) from the steps' own
JSON summaries, so it stays in step with the numbers above.
[`plots/abstract_slide.png`](plots/abstract_slide.png) is a screenshot of that page, for contexts
that can only show an image.

## References

- Tsuboyama, K., Dauparas, J., Chen, J. *et al.* (2023). Mega-scale experimental analysis of protein
  folding stability in biology and design. *Nature* **620**, 434–444.
  [doi:10.1038/s41586-023-06328-6](https://doi.org/10.1038/s41586-023-06328-6). Data: Zenodo 7992926.
- Lin, Z., Akin, H., Rao, R. *et al.* (2023). Evolutionary-scale prediction of atomic-level protein
  structure with a language model. *Science* **379**, 1123–1130. (ESM-2, ESMFold.)
- Meier, J., Rao, R., Verkuil, R. *et al.* (2021). Language models enable zero-shot prediction of the
  effects of mutations on protein function. *NeurIPS 34*. (Masked marginals.)

---

*The commissioning brief is reproduced verbatim in [`../BRIEF.md`](../BRIEF.md), together with the
places this research departed from it — the author's name is Tsuboyama, not "Suboyama"; "marginal
likelihood mode" was implemented as masked marginals; and double mutants, which the brief asked for,
were removed from scope by instruction.*
