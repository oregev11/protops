# The original brief

This is the request this research was commissioned with, reproduced **verbatim and unedited**, so
the final report can be read against what was actually asked for. This file *is* the verbatim copy;
[`08_writeup/REPORT.md`](08_writeup/REPORT.md) points back here rather than re-quoting it, so there is
only one copy to keep honest.

Three notes on how the research departed from it, all recorded here rather than quietly:

- **The brief asks for single *and* double point mutations. This research covers singles only.**
  An earlier revision did cover both; the scope was narrowed to single point mutations by
  instruction, and the doubles analysis was removed rather than left alongside. This is the largest
  departure from what was commissioned, so it is stated first. Two consequences worth knowing:
  deliverable 5 of the brief ("separately evaluating single and double point mutations") is answered
  for singles only; and the 40 domains were selected by *double*-mutant count before the narrowing,
  which is now an irrelevant criterion — see [`02_pick_domains/step.md`](02_pick_domains/step.md)
  and the limitations of [`08_writeup/REPORT.md`](08_writeup/REPORT.md).
- The citation below gives the first author as "Suboyama". The correct spelling is **Tsuboyama**;
  the DOI in the brief resolves to the right paper, which is what we used.
- The brief asks for "ESM2 in marginal likelihood mode". We used **masked marginals** (Meier et al.
  2021), which is what protops' `esm2` model implements as `esm2_mm` and the standard form of that
  method. See `03_esm2_score/step.md`.

---

> ### Project Objective
>
> The goal of this project is to use ProTops to evaluate the ability of ESM2 to predict the effects
> of single and double point mutations on protein stability (ΔΔG).
>
> ### Background
>
> The study will be based on the dataset published in:
>
> Suboyama, K., Dauparas, J., Chen, J. et al. (2023). *Mega-scale experimental analysis of protein
> folding stability in biology and design*. Nature 620, 434–444.
>
> https://doi.org/10.1038/s41586-023-06328-6
>
> ### Proposed Approach
>
> 1. **Dataset acquisition:** Obtain the experimental dataset containing protein sequences,
>    mutations, and their corresponding experimentally measured ΔΔG values.
>
> 2. **Mutation classification:** Define thresholds to classify mutations into three categories:
>    - **Stabilizing:** Mutations that increase protein stability.
>    - **Neutral:** Mutations with little or no effect on stability.
>    - **Destabilizing:** Mutations that decrease protein stability.
>
> 3. **ESM2 evaluation:** Use ESM2 in marginal likelihood mode to calculate the log-likelihood of
>    each mutant sequence and compare it with the corresponding wild-type (WT) sequence.
>
> 4. **Correlation analysis:** Evaluate whether the difference in log-likelihood between mutant and
>    WT sequences correlates with experimentally measured ΔΔG values.
>
> 5. **Performance assessment:** Assess ESM2's ability to distinguish between stabilizing, neutral,
>    and destabilizing mutations, separately evaluating single and double point mutations.
>
> ### Main Research Question
>
> Can ESM2 sequence likelihood differences between mutant and wild-type proteins serve as a
> reliable proxy for predicting the effects of point mutations on protein stability?
>
> ### Deliverables
>
> 1. **Short academic report:** A concise report describing the dataset, methodology, results,
>    analysis, and conclusions.
> 2. **One-slide abstract:** A single-slide visual summary of the research objective, methodology,
>    key findings, and conclusions.

---

## Where each requested item is answered

| Brief item | Where |
|---|---|
| 1 · Dataset acquisition | [`01_data_tsuboyama`](01_data_tsuboyama/step.md) |
| 2 · Mutation classification (thresholds) | [`01_data_tsuboyama`](01_data_tsuboyama/step.md) — ±0.5 kcal/mol, with ±1.0 as a sensitivity check |
| 3 · ESM2 evaluation (marginal likelihood) | [`03_esm2_score`](03_esm2_score/step.md) |
| 4 · Correlation analysis | [`04_correlation`](04_correlation/step.md) |
| 5 · Performance assessment | [`05_classification`](05_classification/step.md) — **singles only**; the "vs doubles" half of this item is out of scope (see the first note above) |
| Deliverable 1 · Short academic report | [`08_writeup/REPORT.md`](08_writeup/REPORT.md) |
| Deliverable 2 · One-slide abstract | [`08_writeup/plots/abstract_slide.png`](08_writeup/plots/abstract_slide.png) |
