# 06 · Where on the protein is ESM-2 wrong?

## What this is about

A protein is a chain of **amino acids** — 20 chemical building blocks — that folds into a specific
3D shape. **ΔΔG** is the experimentally measured change in how firmly it holds that shape when one
amino acid is swapped for another, in kilocalories per mole (kcal/mol).

> **Sign convention — the paper's, not the common one.** Tsuboyama 2023 reports the free energy of
> **unfolding**, so a stable protein has a *positive* ΔG and a helpful mutation *raises* it:
> **ΔΔG > 0 = stabilizing, ΔΔG < 0 = destabilizing**. Much of the literature (and FoldX/Rosetta-style
> predictors) instead uses the free energy of **folding**, which is *negative* for a stable protein,
> so there a *negative* ΔΔG is the stabilizing one. **We follow the paper's unchanged.** Full
> statement in [`../README.md`](../README.md).

**ESM-2** is a protein language model: trained only to predict which amino acid belongs at a
position given the rest of the sequence, never shown stability or structure. Its score here,
**`esm2_mm`**, is how much less *natural* the mutant looks to it than the original (the **wild
type**); negative means less natural.

**ESMFold** is a structure predictor built on the same ESM language model: give it a sequence and it
returns 3D coordinates. It reports its own confidence as **pLDDT** (0–100, higher = more confident;
below about 70 the model should not be trusted geometrically) and **pTM** (0–1, confidence in the
overall shape).

Two more terms this step uses. **Burial** is how enclosed a residue is — measured here as the number
of neighbouring Cα atoms within 10 Å, a simple proxy for "buried in the core" (many neighbours)
versus "on the surface" (few). A **purification tag** is a short stretch of sequence added to a
protein *only* so it can be manufactured and purified — a `HHHHH` His-tag sticks to a nickel column,
and `NLYFQG` is the scar left after the TEV protease cuts a tag off. **Tags are not part of the
natural protein and do not hold the fold together.**

The goal of this research is to find out whether ESM-2's sequence likelihood can stand in for a
measured ΔΔG, for single point mutations.

This is step 6 of 7. Steps 04 and 05 established *how much* ESM-2 agrees with the measurement
(pooled ρ = +0.407, +0.548 within the median domain; weak at every classification task). What they cannot say is
**where**: a domain-level ρ of +0.64 is equally consistent with "uniformly mediocre everywhere" and
"excellent in the core, backwards on the surface", which are completely different statements about
the model.

The goal of this step is to put the agreement **on the structure**, residue by residue.

For that purpose we fold **two** domains with ESMFold and colour both by where ESM-2 and the
measurement disagree. Two, not one, deliberately: step 04 found per-domain performance varies
enormously, so a single structure would show one case and invite the reader to generalise from it.
We take the best-behaved domain and a failing one, so any pattern has a control:

| domain | residues | ESM-2 on singles | why it is here |
|---|---|---|---|
| **3DKM** | 72 | ρ = **+0.641** | ESM-2 works |
| **2MCH** | 64 | ρ = **−0.119** | ESM-2 is slightly *backwards* |

Both wild types go in **one** `esmfold generate` run: a run's cost is dominated by the 4–6 min VM
start-up, not by the ~45 s of folding, so two sequences cost the same as one. Hardware from
`models/esmfold/README.md` `## Hardware`: ubiquitin (76 residues) peaks at 8.1 GB and folds in ~45 s
on a T4, and both our sequences are *shorter* than that, so a **T4 (16 GB, `g4dn.xlarge`, $0.53/h)**
is the smallest GPU that fits. Expected spend ≈ $0.05.

We expect buried residues to be more fragile than exposed ones (a real biophysical fact, so it
a sanity check on our structure), and we expect ESM-2's errors to be spread over the
domain rather than concentrated anywhere in particular.

## What this step gave

**The expectation about scattered errors was wrong, and the step found a concrete, nameable cause
of failure.** In the failing domain **2MCH, the five worst residues are positions 4, 3, 2, 5 and 1 —
all inside a seven-residue His-tag.** The measurement says mutating that tag changes stability by
**−0.06 kcal/mol** (nothing, as expected: a tag does not hold the fold up), while ESM-2 scores it
**−4.18**, treating it as highly conserved and defending it strongly. ESM-2 is scoring how
*natural* `HHHHHGS` looks, which has nothing to do with stability.

**Removing those 7 tag residues removes essentially all of 2MCH's "backwards" behaviour:**
per-mutation ρ goes from **−0.112 to +0.024**, and per-position ρ from **−0.216 to −0.023**. So
ESM-2 is not *inverted* on this domain — it is **uninformative**, plus one systematic artefact.
This corrects how step 04 described 2MCH.

**A second finding, from the fold confidence.** The domain ESM-2 fails on is also the one ESMFold
cannot fold: **2MCH pLDDT 52.7 / pTM 0.24** (unreliable) against **3DKM pLDDT 83.7 / pTM 0.81**
(confident). Both models share the same underlying language model, so a low pLDDT may flag
sequences whose ESM-2 ΔΔG scores should not be trusted — a cheap, usable confidence signal. **With
only two domains this is a hypothesis, not a result.**

The burial sanity check passes on the reliable structure: 3DKM gives ρ = **−0.582** between burial
and measured ΔΔG — buried residues really are more fragile.

Caveat: n = 2 domains, and 2MCH's own geometry is unreliable, so **its** burial number (−0.178)
should not be quoted.

## Visual summary

```
                  3DKM  (ESM-2 works)          2MCH  (ESM-2 "fails")
  fold quality    pLDDT 83.7  pTM 0.81         pLDDT 52.7  pTM 0.24   <- cannot be trusted
  per-position ρ  +0.770                       -0.216
  burial vs ΔΔG   -0.585  (buried = fragile)   -0.178  (unreliable geometry)

  THE FINDING — 2MCH's five worst residues are 4, 3, 2, 5, 1: ALL in its His-tag.

      residues 1-7 = HHHHHGS, a purification tag, NOT part of the natural protein
          measured ΔΔG there  -0.06 kcal/mol   "mutating the tag does nothing"
          ESM-2 score there   -4.18            "do not touch this, it is conserved"
                                 ^ ESM-2 scores NATURALNESS, and a His-tag looks
                                   very recognisable — but it holds up no structure

      drop those 7 residues:   per-mutation ρ  -0.112  ->  +0.024
                               per-position ρ  -0.216  ->  -0.023

  => ESM-2 is not BACKWARDS on 2MCH. It is UNINFORMATIVE, plus one artefact.
     Only 3 of the 34 scored domains carry such a tag (2MCH, 3DKM, 4G3O; step 07
     swept all 34), so this does not overturn the headline numbers -- but it is a
     real, nameable failure mode.
```

![](plots/summary.png)

## The plots

![](plots/structure_3DKM.png)

**What it shows:** four views of **3DKM**, the domain ESM-2 handles well (structure from **RUN-90**,
`esmfold generate`). Top left: the measured ΔΔG and the ESM-2 score per residue, both z-scored onto
one scale, with **residue position on the X axis**. Bottom left: their difference per residue — red
where ESM-2 is more optimistic than reality, blue where it is more pessimistic. Top right: measured
ΔΔG against burial, coloured by that same disagreement. Bottom right: the Cα trace in 3D, coloured
the same way.

**How to read it:** in the top-left panel, two curves rising and falling together means the model
tracks the measurement along the chain. In the top-right panel, a downward trend means buried
residues are more fragile — the expected biophysics.

**Takeaway:** the two curves do move together through the body of the domain (per-position
ρ = **+0.770**, higher than the per-mutation +0.641 because averaging over substitutions cancels
noise). The burial trend is clearly negative (**−0.582**): buried residues are more destabilizing
when mutated, exactly as they should be, which is a real check that this structure is sane. The
disagreement bars are **not** uniform — positions ~1–17 are systematically red and ~18–31
systematically blue — so even in the good case the error is structured, not noise. 3DKM's own tag
(`NLYFQG`, residues 1–6) is *harmless* here: dropping it slightly **lowers** ρ (+0.641 → +0.597).

![](plots/structure_2MCH.png)

**What it shows:** the identical four views for **2MCH**, where ESM-2 appeared to be backwards.

**How to read it:** same as above. The thing to look for is whether the disagreement is spread out
or concentrated.

**Takeaway:** it is **concentrated**. The bottom-left panel shows five huge blue bars at residues
1–5 (reaching −3.9 z units, against a typical |error| of 0.95 elsewhere) — ESM-2 is wildly more
pessimistic than reality about its His-tag. In the top-left panel the blue ESM-2 curve plunges to
−3 at the N-terminus while the red measured curve sits flat and high: the measurement says "these
residues do not matter", ESM-2 says "these are the most important residues in the protein". The
top-right panel also shows the burial range is compressed (3–16 neighbours versus 5–26 for 3DKM),
which is what an unfolded, low-confidence model looks like — **this is why 2MCH's burial correlation
must not be quoted.**

**3D review.** Open either structure yourself:

```bash
cd research/esm2_ddg/06_structure
pymol pymol/3DKM.pml       # or pymol/2MCH.pml
```

Each script loads two objects from `data/` by relative path — `<domain>_error` (B-factor = ESM-2
minus measured, red = ESM-2 too optimistic, blue = too pessimistic) and `<domain>_measured`
(B-factor = mean measured ΔΔG) — colours them by B-factor on the same scale as the 2D figures,
shows the six worst-disagreeing residues as labelled green sticks, and orients the view. Only one
structure is loaded per object, so no alignment is needed. **PyMOL is not in the Pipfile and was not
run here, so the `.pml` scripts are unverified by me.** The same values are in the B-factor column
of `data/<domain>_error_bfactor.pdb` and `data/<domain>_measured_bfactor.pdb`, so any viewer
(PyMOL, Mol*, ChimeraX) can colour by them.

## The runs

| | |
|---|---|
| run | **RUN-90** — `esmfold` / `generate`, 2 sequences, 1 shard |
| GPU | T4 (`g4dn.xlarge`, $0.53/h); both sequences shorter than the 76-residue 8.1 GB benchmark |
| in / out / failed | 2 sequences in / 2 structures out (STR-1135, STR-1136) / 0 failed |
| confidence | 3DKM pLDDT 83.7, pTM 0.81 · **2MCH pLDDT 52.7, pTM 0.24** |
| analysis input | 2,369 single mutants on these two domains, from RUN-50 and RUN-70 |
| outputs | `data/position_summary.json`, `data/*_bfactor.pdb`, `pymol/*.pml` |
| command | `bash research/esm2_ddg/06_structure/run.sh` |

Structures were matched to domains **by sequence**, not by filename, because `structures get` saves
them as `STR-n.pdb` with no domain name in them.

## What this shows, honestly

This step set out to make a picture and instead found the most concrete, actionable result in the
research: a **named, mechanistic failure mode**. ESM-2 scores *naturalness*, and a purification tag
is a very recognisable, highly "expected" motif — so the model defends it, while the experiment says
it contributes nothing to folding. That is not a tuning problem; it is the objective the model was
trained on, behaving exactly as designed, on a piece of sequence that should never have been scored
for stability at all.

**Five things to hold against this.**

First, **n = 2 domains.** Everything here — the tag effect, the pLDDT association, the burial check
— rests on two proteins chosen precisely because they were extreme. The tag mechanism is
well-understood enough to state plainly; the **pLDDT-as-confidence idea is a hypothesis only**, and
with two points it could not be otherwise. Testing it would mean folding all 34 domains and
correlating pLDDT against per-domain ρ — a real follow-up, not done here.

Second, **2MCH's structure is not trustworthy and we used it anyway.** pLDDT 52.7 means ESMFold does
not know this shape. Its burial numbers are therefore reported but should not be relied on, and the
3D panel for 2MCH is a picture of a model that is probably wrong. We kept it because the *finding*
(the tag) comes from the sequence and the measurement, neither of which depends on the structure —
but the structural half of that figure is weak evidence and is labelled as such.

Third, **the tag correction changes a claim made in step 04.** That step listed 2MCH as a domain
where "ESM-2 is slightly *backwards*" (ρ = −0.119), treating it as a genuine biological failure.
With the tag removed it is **+0.024** — uninformative, not inverted. Step 04 has been annotated.
Three of the 40 domains carry such a tag (2MCH's His-tag; 3DKM's and 4G3O's TEV remnants), so the
pooled headline numbers are not materially affected — but **4G3O, which step 04 flagged as
(+0.522 on singles, and the second-largest tag-free move at −0.030) also carries a TEV remnant and was not
re-examined here.** That is an open loose end.

Fourth, **burial is a crude proxy.** Counting Cα neighbours within 10 Å is not solvent accessibility;
a proper calculation needs DSSP, which is not in the Pipfile. It is good enough to confirm the
expected direction on 3DKM and no more.

Fifth, **we did not test the obvious fix.** If tags are the problem, the clean experiment is to strip
every tag across all 34 domains and recompute the headline correlations. That is cheap (no GPU) and
is the first thing step 07 should flag as further work.

## Next

Step 07 writes the report: the academic summary and a one-slide abstract, pulling together the
correlation result (04), the classification result (05) and this structural failure mode (06) —
including the honest list of what remains untested.
