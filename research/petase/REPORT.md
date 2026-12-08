# Do protein language-model scores track the stability of PETase variants? A small protops case study

*Ofir Regev · protops · data: [`data/petase/`](../../data/petase) · step-by-step reproduction: [README](README.md)*

## Abstract

We used protops to redesign 14 positions of *Ideonella sakaiensis* PETase (IsPETase, PDB 5XJH) with ESM-IF (50 unique designs) and scored the designs together with 25 literature controls (wild type, three published stabilized variants, two less-stable variants and 19 destabilizing single mutants) with two models: ESM-2 (sequence likelihood) and ESM-IF (likelihood of the sequence given the backbone). The two scores agree with each other (Spearman ρ = 0.48, n = 75, p = 1e-5). Neither score, however, separates the stabilized controls from the destabilizing ones: the three stabilized variants lie at the wild-type score (FAST-PETase, ThermoPETase) or below it (DuraPETase). Likelihood scores are therefore useful as an agreement check and a filter, not as a stability predictor. The whole analysis was run, recorded and is reproducible through protops.

## 1. Methods

**Design.** Positions were chosen from three papers on stabilizing IsPETase (14 positions in the structure's numbering: 117, 119, 121, 140, 159, 165, 168, 180, 186, 188, 214, 224, 233, 280). ESM-IF (temperature 1.0, seed 1) sampled these positions on the 5XJH backbone; the other 249 residues are fixed. 50 unique designs resulted.

**Controls.** Wild type; ThermoPETase, DuraPETase and FAST-PETase (stabilized, reported by the authors); GRAPE-S214H-D186H-I168R and ThermoPETase+N246D (reported less stable); 19 single mutants reported to destabilize.

**Scores.** `esm2_ll`: mean per-residue log-likelihood of the full sequence under ESM-2 650M. `esm_if_ll`: mean log-likelihood of the sequence given the backbone under ESM-IF. Higher means "more natural" / "better fit"; neither is a stability measurement. All runs, inputs, parameters and outputs are stored in the protops catalog and re-runnable from the [README](README.md).

## 2. Results

### 2.1 The ESM-2 score barely moves, and the controls do not sort by stability

Because 249 of 263 residues never change, `esm2_ll` varies only in the third decimal. The designs span −0.397 to −0.372 (mean −0.385; wild type −0.380). The controls sit inside this range (Fig. 1).

![Fig. 1](figures/fig1_esm2_hist.png)
**Fig. 1.** Distribution of `esm2_ll` over the 50 designs, with each control as a vertical line.

Relative to the wild type (Fig. 2), the stabilized variants are not above it: FAST-PETase (−0.0003) and ThermoPETase (−0.0008) are essentially at the wild type, and DuraPETase is among the lowest-scoring controls (−0.0103). Several destabilizing singles score higher than the wild type (G79P, K252A, K252L, G254T).

![Fig. 2](figures/fig2_controls_vs_wt.png)
**Fig. 2.** `esm2_ll` of each control minus the wild type's (green: stabilized, orange: reported less stable, red: destabilizing single).

### 2.2 Designs, substitutions and what ESM-IF chose

More substitutions do not by themselves mean a much lower ESM-2 score (Spearman ρ = −0.28 between substitution count and `esm2_ll` over the designs; Fig. 3). Fig. 4 shows what ESM-IF chose at the 14 positions, and Fig. 5 shows that it partly re-picks the authors' substitutions, which is partly circular because the positions came from those papers.

![Fig. 3](figures/fig3_nsubs.png)
**Fig. 3.** Substitutions against the wild type versus `esm2_ll`, per design.

![Fig. 4](figures/fig4_heatmap.png)
**Fig. 4.** Share of designs choosing each amino acid at each free position (wild-type residue in the column label).

![Fig. 5](figures/fig5_literature_subs.png)
**Fig. 5.** Share of designs carrying each literature substitution that appears in the designs.

### 2.3 ESM-2 and ESM-IF agree with each other, but not with stability

The two scores are positively correlated over all 75 sequences (Spearman ρ = 0.48, p = 1e-5; designs only ρ = 0.40, p = 0.004; controls only ρ = 0.43, p = 0.03). Fig. 6 shows the controls forming a tight group at high ESM-IF values (about −0.84 to −0.90, close to the wild type at −0.849), and the designs, which carry up to 12 substitutions, spread lower (mean −0.955). The stabilized variants fall inside the control group, not apart from it: FAST-PETase (−0.838) and ThermoPETase (−0.849) are at the wild type, and DuraPETase (−0.938) is the one stabilized variant that both models place low.

![Fig. 6](figures/fig6_esm2_vs_esmif.png)
**Fig. 6.** `esm2_ll` against `esm_if_ll` for all designs and controls (colours as above).

## 3. Discussion

The take-home message is a cautious one. Two independent models, a sequence-only one and a backbone-aware one, rank these sequences consistently (ρ ≈ 0.5), so the score is stable and meaningful as a "naturalness" measure. But on the one experiment that tests whether it reflects thermostability, the three published stabilized variants against the 21 reported-worse ones, it does not: stabilized variants are not ranked above destabilizing ones, and the most heavily engineered one (DuraPETase, +31 °C reported) scores lowest. This matches the expectation that likelihood scores reflect evolutionary plausibility rather than melting temperature. Their practical use is as a filter and prior (for example, discarding designs the models both find very unnatural), followed by stability predictors (FoldX, Rosetta) and a melting curve.

**Limitations.** Only three stabilized controls, so no significance test on them is meaningful; one structure and one design region chosen from the same papers as the controls; one seed and one temperature (1.0); designs have many more substitutions than the controls, which by itself lowers ESM-IF scores in Fig. 6; no experimental data for the designs.

## 4. Reproducibility

Everything above comes from [`data/petase/scores.csv`](../../data/petase/scores.csv), written by the protops runs in the [README](README.md) (about 40 minutes, laptop CPU, no cost). The figures are the notebook's plots, kept in [`figures/`](figures). The same commands run unchanged on a lab server over ssh or on cloud GPUs.
