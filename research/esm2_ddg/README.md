# Can ESM-2 sequence likelihood stand in for a measured ΔΔG?

> **About this research.** This is an example of a research task executed by Claude (Sonnet 5.5)
> on protops' AWS infrastructure. The work was done by Claude in a few hours, with minimal human
> intervention.

**Question.** Does the ESM-2 masked-marginal log-likelihood difference between a mutant protein and
its wild type track the experimentally measured change in folding stability (ΔΔG), for **single
point mutations**?

**Answer.** Within one protein, yes — usefully. Across proteins, not at all. Pooled over 37,373
single mutations in 34 natural domains the correlation is ρ = **+0.407**, but that single number is
a mixture of two different things: **within** a domain it is **+0.548** (median of 34), and
**between** domains it is **−0.030**. As a classifier it is weak (best ROC-AUC **0.702**); as a
*filter* it is genuinely useful — **17 of the 50 mutations it likes most are truly stabilizing (34%)
against a 3.95% base rate, an 8.6× enrichment**. Use it to shortlist mutations of one protein. Never
to compare proteins, and never as an estimate of stability in kcal/mol.

📄 **[The full report](08_writeup/REPORT.md)** · 🖼 **[The one-slide abstract](08_writeup/plots/abstract_slide.html)** (open it in a browser; the image below is a screenshot of it)

![](08_writeup/plots/abstract_slide.png)

---

## Scope: single point mutations only

This research covers **single point mutations**. The commissioning brief ([`BRIEF.md`](BRIEF.md))
asked for single *and* double mutations, and an earlier revision covered both; the scope was narrowed
to singles by instruction. Multi-substitution measurements are excluded from every number here, and
each step counts the rows it drops rather than silently ignoring them.

## What this is about

*(This is the canonical plain-words background for the whole research. Each `NN_*/step.md` repeats
only the names that step actually uses; `PROGRESS.md` carries a short cut-down of this section.)*

### The biology and the measurement

A protein is a chain of **amino acids** (also called **residues**) that folds into a specific
three-dimensional shape. It only works in that shape, and it only holds that shape by a modest
margin: the folded state and the unfolded, floppy state sit in an energy balance. The size of that
margin is the protein's **folding stability**, written **ΔG** and measured in kilocalories per mole
(**kcal/mol**).

Change a single amino acid — a **point mutation**, written like `A12G` for "the alanine at position
12 becomes a glycine" — and that margin usually shifts. The shift is **ΔΔG**: the mutant's stability
minus the original's. The original, unmutated protein is the **wild type** (**WT**). We sort
mutations into three classes using a ±0.5 kcal/mol cutoff:

- **stabilizing** — ΔΔG > +0.5: the protein holds together better than before;
- **neutral** — |ΔΔG| < 0.5: no real change;
- **destabilizing** — ΔΔG < −0.5: the protein comes apart more easily.

> ### ⚠️ Sign convention: we use the paper's, which is the opposite of the common one
>
> **Read this before comparing any number here to another dataset or tool.**
>
> | | ΔG of a stable protein | ΔΔG of a mutation that **helps** |
> |---|---|---|
> | **The common convention** (free energy of **folding**) | **negative** | **negative** |
> | **Tsuboyama 2023, and therefore this research** (free energy of **unfolding**) | **positive** | **positive** |
>
> The paper reports the free energy of **unfolding**: how much energy it takes to pull the protein
> apart. A sturdier protein needs more, so a mutation that makes it sturdier **raises** ΔG — giving
> **ΔΔG = ΔG(mutant) − ΔG(wild type) > 0**. Much of the stability literature instead quotes the free
> energy of **folding**, where a **negative** ΔΔG is the stabilizing one; several widely used
> predictors (FoldX- and Rosetta-style) follow that opposite sign.
>
> **We kept the paper's definition throughout**, because it is the ground truth we are measuring
> against and re-signing it would invite exactly the error it looks like it avoids. So everywhere
> here — every plot, table, class boundary and correlation — **positive ΔΔG = stabilizing**.
>
> This is not taken on trust from the text: step 01 **proved it from the data itself** by three
> independent checks (proline is the most destabilizing substitution, glycine second, and 100% of
> the authors' own `Stabilizing_mut` flags fall above zero). See
> [`01_data_tsuboyama/step.md`](01_data_tsuboyama/step.md).
>
> **Practical consequence:** a straight comparison across the two conventions turns a good
> correlation into an equally strong *negative* one. Check before comparing.

Why anyone cares: ΔΔG prediction is how you reason about which human genetic variants break a
protein and cause disease, and how you engineer an enzyme or antibody that survives heat, storage
and shipping. Measuring it is slow; predicting it well would be very useful.

**Tsuboyama et al. 2023** (*Mega-scale experimental analysis of protein folding stability in biology
and design*, Nature 620, 434–444, doi 10.1038/s41586-023-06328-6) is the source of our ground truth.
Before it, decades of individual experiments had produced a few thousand ΔΔG values; this one study
produced roughly half a million. The method is **proteolysis**: a **protease** is an enzyme that
chops up other proteins, but it can only chop one that is unfolded — so the amount of protease a
protein survives reports how stably it is folded. Tagging every variant with a DNA barcode and
sequencing the survivors reads out the whole library at once. Their raw stability number is **K50**,
the protease concentration that destroys half the protein, converted to ΔG and ΔΔG in kcal/mol. The
proteins are all **small domains** — compact, independently folding protein units, here ≤72 residues
— because the method needs clean folding and unfolding.

### The model

**ESM-2** (Lin et al. 2023) is a **protein language model**. Trained on tens of millions of natural
protein sequences with no structural or stability information whatsoever, it learns to predict which
amino acid belongs at a position given the rest of the sequence — the same objective as a text
language model filling in a blank word. The result is a model that scores how **natural-looking** a
sequence is. We use the 650M-parameter checkpoint (`facebook/esm2_t33_650M_UR50D`). Note what it was
*never* told: nothing about stability, energy, or ΔΔG. The whole question is whether "looks like a
real protein" happens to imply "is stably folded".

**Masked marginals** (Meier et al. 2021) is the standard recipe for turning such a model into a
mutation-effect score. Each position in the wild-type sequence is hidden ("masked") in turn, and the
model is asked what belongs there; that one pass yields a probability for all 20 amino acids at that
position. The score of a mutation is then the log-probability of the mutant amino acid minus the
log-probability of the wild-type amino acid. In protops this score is **`esm2_mm`**. Negative means
ESM-2 finds the mutant less natural than the wild type. The score needs **no structure** — sequence
only — which is what would make it cheap enough to be useful.

### How we judge the answer

- **Spearman correlation (ρ)** — a rank correlation: do predicted and measured values *order* the
  mutations the same way? It ignores whether the predicted numbers are on the right scale, which is
  the right question here, since `esm2_mm` is in log-probability units and ΔΔG is in kcal/mol.
- **Pearson correlation (r)** — the familiar straight-line correlation, reported alongside.
- **ROC-AUC** — for a yes/no question ("is this mutation destabilizing?"), the probability that a
  randomly chosen member of the class is scored above a randomly chosen non-member. 0.5 is a coin
  flip, 1.0 is perfect.
- **Top-K precision** — of the K mutations the model likes most, how many are truly stabilizing?
  This is what a protein engineer actually consumes, and it is reported against the base rate, with
  counts and intervals.

### Why the research exists

protops already ranks candidate mutations by these model scores in its design work, and `esm2_mm` is
the cheapest score it has — no structure needed. If that score genuinely tracks measured stability,
it is a legitimate filter and a lot of expensive computation can be skipped. This research attaches
real measurements to that assumption.

---

## Steps

| # | Step | Intent | RUNs | Outcome |
|---|---|---|---|---|
| 01 | [`01_data_tsuboyama`](01_data_tsuboyama/step.md) | get and QC the measured ΔΔG ground truth | — (no model) | ✅ 191,984 singles on 181 natural domains; numbering 100.000% exact; sign proved 3/3 |
| 02 | [`02_pick_domains`](02_pick_domains/step.md) | choose 40 domains, build FASTAs | — | ✅ 43,456 distinct molecules over 2,431 residues; length gate 100% (selection inherited from the doubles era — see its caveat) |
| 03 | [`03_esm2_score`](03_esm2_score/step.md) | `esm2_mm` for every mutant, one run per domain | RUN-50…RUN-85 (34 ok; 6 never started) | ✅ 37,373 singles scored, 0 errors |
| 04 | [`04_correlation`](04_correlation/step.md) | ΔLL vs ΔΔG, and what the pooled number is made of | — | ✅ **within +0.548, pooled +0.407, between −0.030**; monotone (8/9 steps significant) |
| 05 | [`05_classification`](05_classification/step.md) | three-class discrimination, top-K precision | — | ✅ weak classifier (best AUC 0.702); **17/50 top-50 precision, 8.6× base** |
| 06 | [`06_structure`](06_structure/step.md) | two domains folded and coloured by effect and error | RUN-90 (esmfold) | ✅ per-position ρ=+0.770, burial −0.582; **2MCH's failure is a His-tag** (ρ −0.119 → **+0.017**) |
| 07 | [`07_tags`](07_tags/step.md) | strip purification tags across all 34 domains | — | ✅ null in aggregate: 304 of 37,373 dropped, Δρ = **−0.0016** |
| 08 | [`08_writeup`](08_writeup/step.md) | the report and the one-slide abstract | — | ✅ [REPORT.md](08_writeup/REPORT.md), [abstract_slide.html](08_writeup/plots/abstract_slide.html) |

## The three figures worth looking at

**The decomposition** — the pooled number is a mixture of a real signal and a null one
(step 04, RUN-50 … RUN-85):

![](04_correlation/plots/summary.png)

**Weak classifier, useful filter** — note the counts and intervals on the top-K bars
(step 05, RUN-50 … RUN-85):

![](05_classification/plots/summary.png)

**Where it goes wrong on the protein** — and the His-tag that explains the one failing domain
(step 06, RUN-90):

![](06_structure/plots/summary.png)

## Not verified

- **The domain set was chosen by double-mutant count**, which is irrelevant to a singles-only study.
  A singles-ranked top 40 would have overlapped the chosen 40 by 25 of 40. No confound is
  detectable at n = 34, but |ρ| < 0.3 cannot be excluded. Re-selecting and re-scoring would cost
  ≈ $2 and was not done — this revision was instructed to use existing data.
- **34 of 40 domains** were scored; six never got a runner and were not retried.
- **One model, one mode, one checkpoint**, and **no baseline** — no FoldX, Rosetta, ThermoMPNN or
  inverse-folding comparison, so this says what `esm2_mm` does, not how it ranks against anything.
- **One dataset, one assay, domains ≤72 residues.** Nothing transfers automatically to large
  proteins or other stability assays.
- **The pLDDT hypothesis is n = 2** and the score-spread hypothesis is n = 34. Neither is a result.
  2MCH's burial statistic must not be quoted at all (pLDDT 52.7 — the geometry is untrustworthy).
- **Nothing was validated in a wet lab**; no design made on these conclusions has been tested.
- The research helpers ([`tsuboyama.py`](tsuboyama.py), [`ddg_stats.py`](ddg_stats.py)) are covered
  by their own `_self_check()` entry points rather than by pytest; `ddg_stats` cross-checks every
  statistic against scipy and scikit-learn.
