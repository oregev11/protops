# 01 · The measured ΔΔG ground truth

## What this is about

A protein is a chain of **amino acids** (**residues**) that folds into one specific shape and only
works in that shape. It holds that shape by a modest energy margin, the **folding stability**, and
changing a single residue — a **point mutation**, written `A12G` for "the alanine at position 12
becomes a glycine" — usually shifts it. The shift is **ΔΔG**, in kilocalories per mole
(**kcal/mol**). The unmutated original is the **wild type**.

**Tsuboyama et al. 2023** (Nature 620, 434–444) measured roughly half a million of these at once.
Their method is **proteolysis**: a **protease** is an enzyme that chops up other proteins, but it
can only chop one that is unfolded, so the amount of protease a variant survives reports how stably
it folds. Every variant carries a DNA barcode, so the whole library is read out in one sequencing
run. The proteins are all small **domains** — compact units that fold independently, here ≤72
residues — because the method needs clean folding and unfolding.

A **PDB id** (like `1UBQ`) identifies a real, experimentally determined protein structure; the
dataset also contains thousands of *designed* sequences, which we exclude, because ESM-2 is trained
on natural proteins and mixing the two would confuse what is being measured.

The goal of this research is to find out whether ESM-2's "looks natural" score can stand in for a
measured ΔΔG, for **single point mutations**. This is step 1 of 8, so nothing has been handed over
yet. The goal of this step is to produce a ground truth we can trust, and to **prove** the two
things that could silently invalidate every later number: that our residue numbering matches the
paper's, and that we have the sign of ΔΔG the right way round.

For that purpose we download the paper's processed tables from Zenodo, filter to usable rows, rebuild
each domain's wild-type sequence two independent ways and require them to agree, and then establish
the sign convention from the data itself rather than from a reading of the text.

We expected on the order of 150,000–200,000 usable single mutations over one to two hundred natural
domains, a ΔΔG distribution centred slightly below zero (most mutations do mild damage), and both
validation gates to pass outright.

## What this step gave

The step results gave **191,984 usable single mutations across 181 natural domains**, inside the
expected range, and every one of those domains carries at least 100 — so step 02's choice is not
constrained by availability. Both gates passed: the residue numbering reconstructs **every variant
exactly (100.000%)**, and all three sign checks agree that **positive ΔΔG means stabilizing**.

One caveat shapes every later step: the classes are imbalanced — **52.1% destabilizing, 44.0% neutral, 3.9% stabilizing**. Steps 04 and 05 therefore use rank- and balance-aware measures and
never bare accuracy.

## Visual summary

![](plots/summary.png)

```
  776,298 rows in the published table
        │  drop multi-substitution rows (184,569), designed sequences (167,249),
        │  pre-mutated backgrounds (103,960), unmeasurable ΔΔG, wide CIs, indels
        ▼
  191,984 usable SINGLE mutations  on 181 natural domains
        │
        ├─ numbering gate   every variant reconstructs exactly      100.000%
        └─ sign gate        3 of 3 independent checks agree         ΔΔG > 0 = stabilizing

  classes:  52.1% destabilizing   44.0% neutral   3.9% stabilizing
```

## The plots

### Where the rows went, and what the kept ones look like

![](plots/summary.png)

**What it shows:** left, the biggest reasons rows were dropped, against the number kept; middle, the
distribution of measured ΔΔG for the kept single mutations with the three class bands shaded; right,
the class balance at ±0.5 kcal/mol. No model is involved anywhere in this step.

**How to read it:** attrition is a result, not a detail — a filter that removed almost everything
would mean the dataset does not support the question. In the middle panel, mass to the left of zero
is damage.

**Takeaway:** a healthy fraction survives, and the ΔΔG distribution sits mostly just below zero:
about half of all single mutations do real damage and about half are tolerated. Stabilizing
mutations are genuinely rare, which is why the later steps measure enrichment against a base rate
rather than accuracy.

### The ΔΔG distribution

![](plots/ddg_distribution.png)

**What it shows:** the measured ΔΔG of all 191,984 kept single mutations, with the ±0.5 kcal/mol
class boundaries marked.

**How to read it:** the x axis is the experiment's answer, in kcal/mol, with negative meaning
destabilizing in this dataset's convention.

**Takeaway:** a long left tail and a thin right one. The asymmetry is the biological fact that makes
this problem hard: there are many ways to break a protein and few to improve it.

### Proving the sign convention from the data

![](plots/sign_convention.png)

**What it shows:** left, mean measured ΔΔG grouped by the residue a position was mutated *to*;
right, the distribution of ΔΔG split by the paper's own `Stabilizing_mut` annotation.

**How to read it:** physical chemistry makes a strong prediction here. **Proline** cannot donate a
backbone hydrogen bond and kinks the chain, so substituting it in should be the most destabilizing
thing you can do; **glycine** adds backbone flexibility and costs entropy on folding, so it should
be second. If the sign were flipped, both would appear at the top of the chart instead of the
bottom.

**Takeaway:** proline is the most destabilizing substitution at **−1.76 kcal/mol** with glycine
second, and **100%** of the authors' own stabilizing flags sit above zero. Three independent checks,
all agreeing: **positive ΔΔG = stabilizing**. This is the opposite of the common
free-energy-of-folding convention, so the finding is recorded prominently in
[`../README.md`](../README.md) — comparing across the two conventions turns a good correlation into
an equally strong negative one.

### How much material each domain has

![](plots/domain_counts.png)

**What it shows:** per-domain counts of usable single mutations for the qualifying natural domains,
and each domain's mutation count against its length in residues — length is what the GPU pays for.

**How to read it:** a near-complete mutational scan of a 70-residue domain is about 70 × 19 ≈ 1,330
possible singles, so a domain near that number has been scanned almost exhaustively.

**Takeaway:** the domains are uniformly well covered (roughly 700–1,350 singles each), and there is
no relationship forcing us to buy long domains to get mutations. Step 02 can choose on other grounds
without a cost penalty.

### Class balance at both thresholds

![](plots/class_balance.png)

**What it shows:** the percentage of mutations in each class at the ±0.5 and ±1.0 kcal/mol bands.

**Takeaway:** nothing is balanced at either threshold, and the stabilizing class is small in both.
Every stabilizing-class claim later in this research carries wide intervals as a direct consequence.

## Runs and commands

This step submitted **no runs** — there is no model here at all, and it spent nothing. It downloads
the published data and validates it.

| RUN | model | task | GPU | in / out / failed |
|---|---|---|---|---|
| — | — | — | — | no model involved in this step |

```bash
bash research/esm2_ddg/01_data_tsuboyama/run.sh
```

The script downloads Zenodo record 7992926 (~1 GB) into a directory of its own, extracts the one CSV
it needs, and runs `analyze.py` under `python -I` with the CSV path as an argument — the download is
untrusted data and is never imported from.

## Result in words

Both gates passed, which is the point of the step. The numbering gate matters because every later
number depends on `A12G` meaning position 12 of *our* reconstructed sequence; a silent off-by-one
would produce plausible-looking but meaningless correlations. We do not take it on faith: the
reference sequence is rebuilt twice — once from what the mutation labels assert about each position,
once from the consensus of variant sequences at positions they do not mutate — and the two must
agree. They did, for every variant.

The sign gate matters even more, because getting it backwards would invert every conclusion while
leaving the magnitudes intact. Rather than trusting a reading of the paper, we required the data to
tell us: proline the worst substitution, glycine second, and the authors' own flags on the positive
side. All three agreed.

**The labelling trap.** 15,665 rows carry a two-substitution label such as `R15Q:T36T` whose second
half substitutes a residue for *itself*, plus 456 where every part is a no-op (so the molecule is
the wild type). Those first 15,665 molecules are **single mutants wearing a two-substitution
label**. A singles-only study that filtered on the shape of the label would have thrown all of them
away — about 9% of the final dataset — so the parser classifies by what actually changes
([`../tsuboyama.py`](../tsuboyama.py), trap 5). This is the one place where the narrowing of this
research to singles could have quietly cost data, and it does not.

**What this sets up.** Step 02 chooses which domains to spend GPU time on and writes the sequence
files the model needs. One thing to carry forward: the domains that were eventually scored were
picked by a criterion from an earlier, wider version of this research, which step 02 explains.
