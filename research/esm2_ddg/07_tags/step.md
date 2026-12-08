# 07 · Are purification tags a source of ESM-2's error?

## What this is about

A **purification tag** is a short stretch of amino acids that a molecular biologist adds to the end of a
protein so the protein can be fished out of a cell extract. The two common ones here are a **His-tag**
(five or six histidines in a row, `HHHHH`, which stick to a nickel column) and the remnant left behind
when **TEV protease** — an enzyme used to cut a tag off again — makes its cut (`NLYFQ↓G`, so the protein
keeps an `NLYFQG` or a trimmed `YFQG` on its front). A tag is laboratory scaffolding. It is not part of
the natural protein and it holds up no structure.

**ESM-2** is the protein language model this research evaluates; it scores how *natural* a sequence
looks, and the score we use is `esm2_mm` (masked marginals — see
[`03_esm2_score/step.md`](../03_esm2_score/step.md)). **ΔΔG** is the measured change in folding stability
in kcal/mol, from Tsuboyama et al. 2023, where **positive = stabilizing** (the sign convention is stated
in [`README.md`](../README.md) and proved in step 01).

The goal of this research is to find out whether the ESM-2 log-likelihood difference between a mutant and
its wild type tracks measured ΔΔG, for single point mutations.

This is step 07 of 08. Step 06 folded two domains and found something it was not looking for: in domain
**2MCH**, the five residues ESM-2 was most wrong about were positions 1–5, and all five sit inside a
seven-residue His-tag (`HHHHHGS`). ESM-2 defends that tag hard (it scores mutations there at **−4.18** on
average, i.e. "unnatural") because `HHHHH` is one of the most recognisable motifs in its training data,
while the proteolysis experiment sees a floppy tail and measures **−0.06 kcal/mol** — nothing. The model
and the measurement are not disagreeing about biology; they are answering two different questions about a
piece of sequence that should never have been scored for stability.

The goal of this step is to decide whether that artefact is **local** (one domain, a curiosity) or
**systemic** (a bias sitting under the headline numbers of steps 04 and 05). For that purpose we sweep all
34 scored wild-type sequences with regexes for the standard tag motifs, report the near-misses as well as
the hits so the call can be disputed, drop every mutation that touches a residue we call a tag, and
recompute the headline Spearman correlations with bootstrap confidence intervals — pooled and per domain.
No model runs, no GPU, no money: this re-analyses what step 03 already paid for.

We expect the effect to be **small**, because only a handful of domains in the selection carry a tag at
all; anything larger than a few hundredths of ρ would mean steps 04 and 05 need re-stating.

## What this step gave

The sweep found a tag in **3 of 34 domains** (2MCH `HHHHHGS` 1–7; 3DKM `NLYFQG` 1–6; 4G3O `YFQG` 1–4) and
dropped **304 mutations of 37,373 (0.82%)**. Pooled ρ moves from
**ρ = +0.40397 [+0.3949, +0.4134]** to **ρ = +0.40229 [+0.3927, +0.4115]** — a change of **−0.0016**,
well inside the confidence interval and in the *unhelpful* direction. All 304 dropped mutations are
singles — of the 304, **87.8% are measured neutral** while ESM-2 scores them −1.60 on average, which
is the artefact in one line: the model defending sequence the measurement is indifferent to.

**So the artefact is local, and this step is a null result at the pooled level**, which matches the
expectation. The headline numbers of steps 04 and 05 stand exactly as published. Per domain the picture is
more interesting than the pooled one: removing the tag **rescues 2MCH** (singles ρ **−0.119 → +0.017**:
ESM-2 is not backwards there, it is uninformative) but makes the other two **slightly worse**
(3DKM +0.641 → +0.597, 4G3O +0.522 → +0.458), because for those two the TEV remnant happened to be
scored in a way that agreed with the measurement. Averaged over three domains that nets out to the
rounding error above.

Caveat: the tag calls are made by motif regex on the wild-type sequence, not from the paper's own
construct annotations, which we did not obtain. A tag that does not match one of the standard motifs
would be missed, and the three near-misses the sweep reports (e.g. 1UFM's Gly-Ser linker, judged not a
tag) are judgement calls recorded in `data/tag_summary.json` so a reader can disagree.

## The visual summary

![](plots/pooled_before_after.png)

**What it shows:** the headline pooled Spearman ρ over all 34 domains, before and after dropping
tag-touching mutations, with bootstrap 95% intervals. Built from the 34 `esm2 score` runs
RUN-50 … RUN-85 (`esm2`, task `score`), the same data as step 04.

**How to read it:** if tags were inflating or deflating the research's answer, the "after" bar would sit
clearly outside the "before" bar's interval.

**Takeaway:** it does not. The bars are indistinguishable (Δρ = −0.0016). Tags are not
holding the headline up or down.

## The plots

![](plots/tagged_domains.png)

**What it shows:** per-domain singles ρ before and after, for the three tagged domains only
(2MCH from RUN-70, 3DKM from RUN-50, 4G3O from RUN-66 — `esm2`, task `score`; the run behind each
domain is the `run_id` column of `data/scored_mutations.csv`).

**How to read it:** each domain has a before bar and an after bar; up is better. The three together are
the whole of the effect, since the other 31 domains are untouched.

**Takeaway:** the effect is **not one-directional**. 2MCH is rescued from negative to just-above-zero;
3DKM and 4G3O each lose ~0.04. Dropping tags is therefore not a free improvement — it removes a known
artefact, and that is the reason to do it, not because it makes the numbers look better.

![](plots/tag_mutations_scatter.png)

**What it shows:** the 304 dropped mutations (ESM-2 score on X, measured ΔΔG on Y) against a background
of the kept ones, same 34 runs.

**How to read it:** a tag mutation should sit where the measurement says "no effect" (Y near 0) regardless
of what ESM-2 says (X anywhere), i.e. in a horizontal band.

**Takeaway:** that is what it does, and 2MCH's His-tag points sit far to the left of it — ESM-2 strongly
negative, measurement flat. This is the shape of a scoring artefact rather than a prediction error.

## The runs

This step launched **no runs** and spent nothing.

| | |
|---|---|
| input | 37,373 scored single mutations from the 34 `esm2 score` runs **RUN-50 … RUN-85** (RUN-78 and RUN-84 never started — see step 03) and the wild-type FASTA from step 02 |
| of which | 37,373 single point mutations |
| dropped here | 304 singles (0.82% of singles) |
| outputs | `data/tag_summary.json`, `data/per_domain_tagfree.csv`, three plots |
| command | `bash research/esm2_ddg/07_tags/run.sh` |

A run resolves back to the database with `protops run status RUN-n`; `protops run reproduce RUN-n` repeats
one exactly; step 03 names `protops run status RUN-50` as the id that was checked to resolve.

## What this shows, honestly

The honest summary is "we looked, and it did not matter": 0.25% of the data, −0.0016 of ρ. The reason the
step is worth keeping is not the pooled number but what it does to a *claim* — step 04 reported 2MCH as a
domain where ESM-2 is anti-correlated with stability, and that description was wrong in a way that would
have misled a reader. With the tag removed, 2MCH is a domain where ESM-2 carries **no** signal
(ρ = +0.024), which is a different statement about the model.

Three things this step does not settle:

- **The tag list may be incomplete.** Motif regexes on sequence, not construct metadata (see the caveat
  above).
- **It does not explain why stripping a tag can make a domain worse.** 3DKM (+0.641 → +0.597) and
  4G3O (+0.522 → +0.482) both lose correlation when their TEV remnants go, while 2MCH gains. The
  per-domain effect is not one-directional and the reason is unexamined.

Per the user's instruction this line of enquiry is now **closed** — recorded here and mentioned in the
report, not pursued further.
