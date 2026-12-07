---
name: research
description: Run a research question end to end with protops (generate, score, compare) and leave a numbered, re-runnable, visual trail in research/<name>/. Use when the user says "research X", "investigate X with protops", "find out whether model A beats B on Y", or runs /researcher.
---

# /research

Turn a research question into a folder a human can read top to bottom and re-run. Everything you do goes through the
`protops` CLI (`bin/protops`), every step is numbered, every step makes at least one picture, and every file protops
produces is downloaded into the same folder, so the folder is the whole story.

## 0. Ground rules
- Work only with the `protops` CLI and the catalog (`sequences`, `structures`, and `run` with `submit`, `wait`, `status`,
  `logs`, `result`, `list`, `reproduce`). Never edit
  `src/` or `models/` for a research; if a model or task is missing, stop and say so (the `create-model-wrapper` skill adds models).
- Python via `pipenv run` (matplotlib/pandas); if a plotting package is missing, say so rather than installing around the Pipfile.
- Check where you are first: `bin/protops whoami` (which API, which code). Cloud or GPU runs cost money: say the estimate
  and ask before `--start-runner` on anything but the local mock/CPU setup.
- No secrets, tokens or the user's paths in any file you write; use `$PROTOPS_API_URL`-style references, never values.
- Anything needing real hardware or a service you did not run is "unverified by me".
- **Every run you mention is named by its RUN id** (section 3d): the `RUN-n` is the handle a human can write down and feed back
  to `protops` to get that run out of `protops-db`, so no sentence, figure, table or file may refer to "the run" or
  "the scoring" without its `RUN-n`.
- Write a plan first (`plans/<name>_plan.md`, local only, git-ignored): question, steps, what each step will show.
- Research folders can be large: do not commit `research/` unless the user asks.

## 1. Pin down the question
Ask only what you cannot infer. Write it in one sentence plus: the **input** (sequences or structures, where they come
from), the **models/tasks** to use (`protops models list`, `run submit --help`), and the **decision** the result feeds
("is X better than Y", "which designs to keep"). Name the folder `research/<short-kebab-name>/`.
Write, once, in the plan: **one plain sentence for each named thing in the question** (each protein, PDB entry, model, metric) and
one for why the research exists. `README.md` carries that paragraph in full — it is the canonical version; `PROGRESS.md` carries a
2-4 sentence cut-down of it, and each `step.md` carries only the names that step uses (section 3c). Write it for someone outside the
field, and extend it in `README.md` whenever a step introduces a new name.

## 1a. Pick the GPU from the model's recommendation
Do this for every step that submits a run, before `--start-runner`; it is the cost estimate section 0 asks you to state.
1. Read the `## Hardware` section of `models/<name>/README.md` (and its row in `models/README.md`) for **each** model, task and mode the step uses.
   Use the row for the *largest input* of the step (longest sequence, `long_chain`, big `--param num_samples`), not the default.
2. Take the **largest** requirement among the models of that step, then the smallest GPU that fits it: `T4` (16 GB, `g4dn.xlarge`, 0.53 USD/h),
   `L4` (24 GB, `g6.xlarge`, 0.81) or `A10G` (24 GB, `g5.xlarge`, 1.01). Pass it as `protops run submit --gpu <G>`. One model per run: each
   run gets the GPU of its own model (a 60M scorer need not run on the card a long-chain generator needs).
3. Write in `step.md` (and the plan): the GPU, the EC2 type, the rough cost (`hours x price`, spot is cheaper and can be interrupted), and why
   (`"proteina long_chain: peak 21 GB (README, estimated) -> A10G"`). If the user already has a GPU box, use what it has when it fits.
4. The README has no `## Hardware`, or it says *estimated*? Say "unverified by me", pick one size up from the estimate, and tell the user. A
   run that fails with out of memory is a result of this step: keep it in the trail, then submit the same `run submit` again with the next GPU up (`run reproduce` repeats a run exactly, so it cannot change the GPU).
5. Needs more than 24 GB, or the section names an `A100`/`H100`? Stop and ask: no EC2 type is wired in for those.
6. A CPU run is fine for the mock and for small checks the README says work on CPU; never for a real campaign.

## 2. Folder layout (fixed)

```
research/<name>/
  README.md                 the story: question, step table, final figures, conclusion, how to re-run
  PROGRESS.md               live log: one short paragraph per step done, what is next (kept up to date, see section 3b)
  01_<what>/
    step.md                 PLAIN-WORDS BACKGROUND + the answer first, then a VISUAL SUMMARY, the plots each explained,
                            the exact command(s) and the RUN-n ids (section 3c)
    run.sh                  the exact commands, verbose, re-runnable (set -euo pipefail, echo each step)
    data/                   everything downloaded from protops for this step (fasta/csv/json/pdb)
    plots/                  PNGs this step made (also embedded in step.md); structure_*.png for proteins (section 3a)
    pymol/                  <name>.pml: all relevant structures loaded, aligned, colored (and .pse if PyMOL is on PATH) (section 3a)
    analyze.py              only if there is analysis; reads data/, writes plots/; written as a readable walkthrough (section 3e)
  02_<what>/ ...
  99_conclusion.md          answer to the question, caveats, next steps (or put it in README.md)
```

Rules: two-digit prefixes in execution order; one idea per step; a step never reads another step's *files* directly,
it reads the previous RUN (`--sequences RUN-n`) or copies what it needs into its own `data/`, so each folder stands alone.

## 3. Doing a step (repeat for each)
1. **Write the background and the intent** in `step.md` before running (section 3c items 1-2): what every named thing is, what the
   research is for, what *this* step is for, how you will do it and what you expect.
2. **Run through protops**, writing the commands into `run.sh` as you go:
   - input: `protops sequences import x.fasta`, `protops structures import x.pdb` (prints `SEQ-n` / `STR-n`), or a previous `RUN-n`;
   - `protops run prep ...` to preview the cleaning (bleaching) when inputs are odd;
   - `protops run submit --model M --task generate|score ... [--param k=v]` (queues, prints `RUN-n`), then
     `protops run wait RUN-n`, `protops run status RUN-n`, `protops run logs RUN-n` on failure;
   - add `--gpu <G>` from section 1a; local CPU/mock runs may use `--start-runner`; otherwise see section 0 on cost.
3. **Download into the step's `data/`, with the run id in the name** (section 3d): `protops run result RUN-n --format csv --out
   data/RUN-n_<name>.csv` (also `fasta`/`json`); structures: `protops structures get --run RUN-n --out
   data/structures/RUN-n/` (the files inside are named `STR-n.pdb`, so the id has to be on the directory). Keep the raw
   download untouched; derived tables go next to it with a clear name that keeps the id.
4. **Visualize, always**: at least one PNG per step in `plots/`, built from `data/` by `analyze.py` (written to be read, section 3e; matplotlib; label axes
   and units, title says the takeaway, one message per figure; the run id goes in the title or caption — section 3d).
   **Per-protein-position quantities (per-residue score, mutation effect, pLDDT, conservation, mutated/designed positions) always
   put the residue position on the X axis** (line, bars, or heatmap with position as columns) whenever possible; use another layout
   only when position cannot be the axis (say why in `step.md`). Sensible defaults: score histograms/violins per model, scatter
   of model A vs B score with the diagonal, ranked-bar of top-N designs, per-position heatmap for mutation scans, pLDDT/RMSD
   boxplots for structures. Open the PNG yourself (Read) and fix it if it is unreadable.
   **Proteins: always add a structure figure (section 3a)**, especially when the claim is about function-structure or positions.
5. **Write the result** in `step.md` following section 3c, in that order: the plain-words answer first ("the step results gave ..."), then the
   visual summary, then every main plot embedded with `![](plots/x.png)` and explained, then the runs table with the RUN-n and its model
   image/commit (from `protops run status RUN-n`) and counts (in / out / failed), then the honest paragraph on what it shows, including
   what looks wrong. A failed or surprising step stays in the trail: explain it, then add the next step.
6. **Update `README.md`'s step table** (step, intent, RUN ids, one-line outcome, link) and `PROGRESS.md` (section 3b) before moving on.

## 3a. Protein work: a colored structure example
Whenever the research touches proteins, at least one step shows a structure colored by what the step is about. It is
mandatory when the text talks about function vs structure, positions, motifs, mutations, interfaces or confidence.
- Source: a structure from the catalog (`protops structures get ...`) or one generated in the research; never an external download.
- Color by the quantity of the claim: per-residue score (ESM2 log-likelihood, mutation effect), pLDDT, conservation, mutated /
  designed / fixed positions, active-site or interface residues (highlight them, grey the rest, label a few by residue number).
- Render with what the Pipfile has (no new installs): `Bio.PDB` to parse, matplotlib 3D C-alpha trace or ribbon-like line colored
  by the value, with a colorbar and the residue numbers of the highlighted positions. Title states the takeaway.
- Also write `data/<name>_colored.pdb` with the value in the B-factor column, so the user opens it in PyMOL / Mol* and
  colors by B-factor; say so in `step.md`.
- **PyMOL 3D view (mandatory, next to the 2D figure, not instead of it)**: write `pymol/<name>.pml`, a script the user opens
  with `pymol pymol/<name>.pml` (run from the step folder) to review the 3D structure themselves. It:
  - loads **every relevant structure** of the step (input, designs, predictions, reference) from `data/` by **relative path**,
    one object per structure named by its id (`STR-12`, `RUN-7_design_03`), never an absolute or user path;
  - **aligns** them onto one reference when there is more than one (`align` for similar sequences, `cealign` for low sequence
    identity or different lengths), and prints the RMSD of each with `print`; say which reference and method in `step.md`;
  - colors each object by the step's quantity from its B-factor column (`spectrum b, <palette>, <obj>`, same scale and
    direction as the 2D figure), shows the highlighted residues as sticks with labels by residue number, cartoon for the rest;
  - groups the objects (`group`), sets a clean view (`orient`, white background), and ends with comments naming what to look at.
  PyMOL is not in the Pipfile: write the `.pml` as plain text, do not install PyMOL. If `pymol` happens to be on PATH, also
  save `pymol/<name>.pse` (`pymol -cq pymol/<name>.pml -d 'save pymol/<name>.pse'`); otherwise say the script is
  "unverified by me". In `step.md`, add a "3D review" line with the open command and what each object is.
- Tie sequence position to structure: when a plot has a position axis (heatmap, per-residue bars), the structure figure uses the
  same numbering and color scale, and `step.md` names the residues and where they sit (core, surface, loop, pocket).
- If no structure exists for the protein, say so, and run a structure-prediction step first if a model is available.

## 3c. `step.md` explains itself, then shows (mandatory)
`step.md` is read by someone who did not plan the research and does not know the field: a colleague, the user in three
months, a reviewer. They must be able to follow it **without opening anything else and without asking what a word means**.
So every `step.md` explains in plain sentences before it shows anything, in this order:

1. **Background in plain words** (required, written before the run, prose, not a list of nouns — as long as the step's names
   need and no longer; the example below is a normal length):
   - **one sentence for every named thing the step itself uses** — each protein, gene, PDB entry, model, task, metric,
     threshold: what it *is* and why it is in this research. A step stands alone (section 2), so define a name again even when an
     earlier step defined it; but define only the names *this* step uses, not the whole research's glossary — the full
     version lives once in `README.md`. Expand every abbreviation on first use (`RBD (receptor-binding
     domain)`), including the ones that feel obvious to you. If a reader has to look a word up, the step is not done.
   - **the goal of the whole research** in one sentence, then **the goal of this step** in one sentence, so the reader knows
     where they are in the story (which step of how many, what the previous step handed over).
   - **how this step pursues that goal** ("for that purpose we ...") and **what you expect** — the number, range or shape that
     would mean it worked, written before you see the answer.
2. **What this step gave** (required, 2-4 lines, same plain voice): the answer up front — "the step results gave 17 interface
   residues and 4 hotspots, in the expected 15-25 range" — plus the one caveat if there is one. The reader gets the verdict
   before the evidence; the figures and tables below are the evidence for it, not a puzzle to solve.
3. **Visual summary** (required, never skipped): one small picture that tells the whole step at a glance. Either one
   dedicated figure (`plots/summary.png`: e.g. a panel of the 2-3 key plots, or an in -> run -> out flow with counts and RUN ids), or
   an ASCII flow / small table with the counts and a one-line verdict. Never a raw mermaid block (see the process rules).
4. **Main plots**: every key plot of the step (not only the summary), each as `![](plots/x.png)` followed by a short explanation:
   - **What it shows**: axes, what a dot/bar/color is, units, the **RUN id(s)** the data came from (`RUN-n`, model, task);
   - **How to read it**: what high/low means, what a good result looks like;
   - **Takeaway**: the one thing to notice, and anything odd. Protein-position plots: position on X (section 3), and name the positions that stand out.
   Plots without an explanation do not count.
5. **Runs and commands** (required, even for a step with a single run): table of `RUN-n` | model | model image/commit (from
   `protops run status RUN-n`) | task | GPU | in / out / failed, one row per run the step submitted — including the runs
   that failed or were superseded — plus the commands (or a link to `run.sh`). The ids are what a reader feeds back to
   `protops run status RUN-n` to pull the run out of the database, so a step that names no id is not finished (section 3d).
6. **Result in words**: the full honest version of item 2 — what the numbers mean for the research question, what surprised
   you, what failed, what the next step does about it.

### The shape of items 1-2 (copy this, fill it in)
Write real sentences in this order; keep the wording, change the content. One line per named thing, no jargon left standing:

```markdown
# 03 · <what this step does>

## What this is about
<Thing A> is <what it is, in one sentence a non-specialist understands>.
<Thing B> is <...>, and matters here because <...>.
<Model M> is <what it does: input -> output>; we use it to <...>.

The goal of this research is to <question, one sentence>.
This is step <N> of <total>: step <N-1> gave us <what it handed over>.
The goal of this step is to <one sentence>.
For that purpose, we <the approach in one or two sentences: which model, which input, which parameters and why>.
We expect <the number / range / shape that would mean it worked>.

## What this step gave
The step results gave <the answer in numbers>, which <does / does not> match that expectation.
<The one caveat, if any.>
```

Rules of thumb: a sentence a reader has to re-read is too dense — split it. Parentheses around a definition are fine, a
wall of them is not. Never open a `step.md` with a command, a table or a figure.

**Too dense (do not do this)** — correct, and unreadable to anyone who was not in the planning conversation:

> **Intent.** Give the design loop clean inputs: the SARS-CoV-2 spike RBD *without* ACE2 (bleaching keeps every protein
> chain, so the whole 6M0J entry would drag ACE2 in), LCB1 as a calibration, and the RBD residues that touch ACE2, from
> which 4 hotspots are picked for RFdiffusion. **Expected:** about 15-25 interface residues.

**The same step, written for a reader:**

> ## What this is about
> The spike protein is what SARS-CoV-2 uses to enter a human cell. Its **RBD** (receptor-binding domain) is the small part
> of the spike that physically grips the cell, and **ACE2** is the human cell-surface protein it grips; PDB entry **6M0J**
> is an X-ray structure of the two stuck together. **LCB1** is a small protein, designed from scratch in 2020, that is
> known to bind this same RBD — we carry it along as a positive control: whatever filter we build must accept it.
>
> The goal of this research is to find out whether protops can design a small protein that plausibly sticks to the RBD.
> This is step 1 of 5, so nothing has been handed over yet. The goal of this step is to produce the inputs the design
> model needs: the RBD on its own, LCB1 on its own, and the handful of RBD residues a binder should aim at.
> For that purpose, we take chain E of 6M0J (the RBD) and drop chain A (ACE2) before importing — protops keeps every
> protein chain it is given, so importing the entry whole would carry ACE2 into every later step — and we compute which
> RBD residues sit within 4 Å of ACE2, then pick 4 of them spread across that surface as RFdiffusion "hotspots".
> We expect 15-25 such contact residues; many fewer or many more would mean the chain or the cutoff is wrong.
>
> ## What this step gave
> The step results gave 17 contact residues, inside the expected 15-25, and 4 hotspots (Y449, Y453, Y489, Y505) spread
> over 23 Å. Caveat: the 4 are really 3 well-separated points plus one near-neighbour — see the selection trace below.

## 3b. `PROGRESS.md` (live, at `research/<name>/`)
A short, always-current file for a reader who just opened the folder. Update it after every step, not at the end.
- **Header**: the question in one sentence, status (`in progress` / `done`), last updated date.
- **What this is about**: 2-4 plain sentences cut down from `README.md`'s background paragraph (section 1, the canonical one) — what the
  proteins/models in the question are and what the research is for — so the first page of the folder is readable by someone who
  knows neither.
- **Steps done**: one entry per step: `NN_<what>`: 1-2 lines on what was done and what it showed, RUN ids, link to `step.md`,
  and the one main figure embedded (`![](NN_x/plots/y.png)`) when it carries the story.
- **Next steps**: a short checklist of what is planned, in order, with the reason for each; move items up to "done" as they finish.
- **Runs used**: the authoritative one-line list of every run of the research, written as each `submit` prints its id
  (`runs: RUN-7, RUN-12, RUN-13 (RUN-9 failed, OOM -> resubmitted as RUN-12)`) — section 3d, and what section 4's gate checks against.
- **Open issues**: failures, surprises, decisions waiting for the user.
Keep it skimmable (under about a page); details live in the `step.md` files. `README.md` is the final write-up, `PROGRESS.md` is the running log.

## 3d. RUN ids in everything you write (mandatory)
A `RUN-n` is that run's human id in `protops-db` (column `runs.hid`, generated from `runs.handle`; the uuid `runs.id` is the
primary key, and the `run` subcommands take either). It is the form a human can write down and read back, so it is
what a write-up carries: with it anyone can pull the run out of the database long after the folder was written —
`protops run status RUN-n` (model image/commit, GPU, state, timings), `protops run result RUN-n` (the outputs),
`protops run logs RUN-n`, `protops run reproduce RUN-n`. Without it, a number in a write-up is an orphan: the reader cannot
check what produced it. So **every mention of a run carries its id**:

- **`step.md`**: in the runs table (section 3c item 5), and in each plot's "What it shows" line (`RUN-n`, model, task);
- **plots**: the id in the title or caption of every figure (`RUN-12 · esm2 score`); a figure built from several runs names
  all of them (`RUN-12, RUN-13`);
- **downloaded files**: the id in the file name (`data/RUN-12_scores.csv`, `data/structures/RUN-7/`), so `data/` maps to the
  database by name alone;
- **`README.md`**: the step table has a RUN ids column, and the final figures and the conclusion name the runs behind them;
- **`PROGRESS.md`**: each step entry lists the ids it used, **and the folder's authoritative run list** — one line kept
  current as you submit, naming every run of the research and what happened to it:
  `runs: RUN-7, RUN-12, RUN-13 (RUN-9 failed, OOM -> resubmitted as RUN-12)`. This line is what section 4's gate checks against,
  so write the id into it the moment `submit` prints it, before the run even finishes;
- **`run.sh`**: echo the id a `submit` printed, and comment the ids a later command consumes (`# RUN-12 -> scoring input`).

Never write "the previous run", "the generation step" or "our scores" with no id next to it. If a run id is unknown —
output from a run you did not submit, or a run whose id you lost — say that in plain words instead of leaving it vague, and
recover it with `protops run list --model <M>` (newest first, no date filter; it also prints each run's uuid).

## 3e. `analyze.py` reads like a walkthrough (mandatory)
`analyze.py` is part of the trail a human reads, not throwaway glue. Someone who knows Python but not this research must
be able to read it top to bottom and follow what happens to the data, without opening `step.md`. Write it as a story:

1. **Module docstring = the plan.** In plain words: what this script answers, what it reads (each input file and the step
   or `RUN-n` it came from), what it writes (each output in `data/` and `plots/`), and a numbered list of its sections in
   order ("1. load the inputs, 2. join scores to measurements, 3. check additivity, ..."). Explain any trick the reader
   would trip over (e.g. "the results CSV has no FASTA header, so we match on the rebuilt sequence").
2. **One banner per section, numbered like the plan, with a paragraph under it** — not a one-word label like
   `# ---- join`. The paragraph says, in full sentences:
   - *what* this section does to the data ("In this section we take the score file of every run and join it to the
     measured ΔΔG of the same mutant, one domain at a time");
   - *how* (the key, the rule, the formula: "we rebuild each mutant's sequence from the wild type plus its mutation label
     and match on that sequence");
   - *why* it is done this way and what would go wrong otherwise ("matching on the label is impossible because ...");
   - *what comes out* (the variable or file name and its shape: "`joined`: one dict per scored mutant, ~N rows") and what
     is reported or skipped (missing rows are counted and printed, never silently dropped).
   ```python
   # =============================================================================
   # 2. Join the model's scores to the measured ΔΔG
   # -----------------------------------------------------------------------------
   # In this section we take the results of every run (one run per domain) and
   # join them to the lab measurements of the same mutants. protops' results CSV
   # carries the mutant *sequence* but not its mutation label, so for every
   # measured mutant we rebuild its sequence (wild type + substitutions) and look
   # it up. Distinct mutation sets give distinct sequences, so the match is exact.
   # Out: `joined`, one row per mutant that has both a score and a measurement;
   # mutants with no score are counted per domain and printed.
   # =============================================================================
   ```
3. **Split `main()` into small named functions, one per section** (`load_inputs`, `join_scores_to_measurements`,
   `check_additivity`, `write_tables`, `plot_*`), each with a docstring saying what goes in and what comes out. `main()`
   then reads as the table of contents: a short sequence of calls in the order of the plan.
4. **Every important calculation is flagged and explained where it happens.** A calculation that produces a number
   the research reports or decides on (a correlation, a deviation, a normalisation, a threshold-based class, an
   average across domains, a statistical test) gets its own comment block right above it, marked `# CALCULATION:` so a
   reader can find them all with `grep`. The block says, in plain words:
   - *what* is computed, written as a formula in plain text ("deviation = score(A:B) − [score(A) + score(B)]");
   - *on what* exactly (which rows, after which filters, pooled or per domain, singles only or both);
   - *why this calculation* answers the question (and why this one and not an obvious alternative, e.g. Spearman
     rather than Pearson because the scores are not on the ΔΔG scale);
   - *how to read the result* (what value would mean what: "0 everywhere = perfectly additive; any non-zero value
     means the model sees an interaction").
   ```python
   # CALCULATION: additivity deviation, one value per double mutant
   #   deviation = esm2_mm(A:B) − [esm2_mm(A) + esm2_mm(B)]
   # Computed only on doubles whose two singles were also scored (same domain).
   # Why: if ESM-2 scores each substitution independently, a double is exactly the
   # sum of its singles and every deviation is 0 (up to float rounding, < 1e-4).
   # Any real non-zero deviation would mean the model captures an interaction
   # between the two positions (epistasis).
   deviations.append(double_score - (score_by_single[a] + score_by_single[b]))
   ```
5. **Comment the non-obvious lines, not the obvious ones**: thresholds and magic numbers (why `1e-4`, why `n > 10`, why
   the axis limits), indexing conventions (1-based positions), units, and every filter that drops data.
6. **Plot functions say what the figure is meant to show** in their docstring (the takeaway the title states, and how to
   read the axes), so a reader can match each `plots/*.png` to the code that drew it.
7. **Names over abbreviations**: `measured_by_domain`, `score_by_sequence`, `deviations` — not `m`, `sd`, `devs`, `s`, `d`.
   Short loop variables are fine only inside a few lines.
8. **Printed output narrates too**: each section prints a header and its key numbers, so the console log of `run.sh` reads
   as a short report of the same story.

Before finishing a step, read `analyze.py` from the top as a newcomer would: any section whose purpose you have to infer
from the code instead of reading it in the comment is a bug in the script.

## 4. Traceability checklist (before you finish)
- **the readable-analysis gate** (section 3e): every `analyze.py` has a module docstring with the numbered plan, one numbered
  banner + explanatory paragraph per section (what, how, why, what comes out), `main()` reading as the table of
  contents, a `# CALCULATION:` block (what, on what, why, how to read it) above every calculation that yields a
  reported number, and no unexplained threshold or silent filter;
- **the plain-words gate**: every `step.md` opens with the background prose (section 3c items 1-2) — every named protein, model and
  metric explained on first use, every abbreviation expanded, the research goal and this step's goal each in a sentence, the
  approach, the expectation, then the answer in numbers — *before* the first figure, table or command. Re-read one step as if
  you knew nothing about the project: any word you could not explain to a colleague is a bug in the step;
- every `step.md` has the visual summary and each main plot explained (what / how to read / takeaway — the ids are the
  gate's business, above), and
  per-position plots have the position on X (or the reason they do not);
- **the run-id gate** (section 3d), checked both ways so a run that was never written down cannot slip through:
  1. compare the ids in the folder with the authoritative list in `PROGRESS.md`:
     `grep -rho 'RUN-[0-9]\+' research/<name> | sort -u -V` — every id in that list must appear in the folder, and every
     id in the folder must appear in that list (a run in the list but nowhere else was used and never documented; one in
     the folder but not the list means the list is stale);
  2. for each id in the list: it appears in its `step.md` runs table, in the caption of every figure built from it, in the
     name of the file(s) downloaded from it, and in `README.md`'s step table;
  3. read the prose of `README.md` and each `step.md` for a claim about a run that names no id ("the designs scored
     better") and put the id in;
  4. prove one id actually resolves: run `protops run status RUN-n` for one of them (read-only, free) and keep its first
     line in the step. An id that does not resolve is a typo, and a typo'd id is worse than none;
- every number or plot can be traced: figure → `analyze.py` → `data/` file → `RUN-n` → command in `run.sh`;
- `run.sh` of every step runs top to bottom on a clean checkout of the folder (or the step says why not);
- `protops run reproduce RUN-n` is the way to repeat a run exactly; mention it where a step is expensive;
- `PROGRESS.md` matches reality (done steps, next steps) and the protein structure figure(s) and the PyMOL `.pml` (structures aligned) exist when proteins are involved;
- the README opens with the question and the answer in two lines, then the canonical plain-words background (section 1: every protein,
  model and metric of the research, and why it exists), then the step table (with its RUN ids column), then the 1–3 best
  figures, each captioned with the run(s) behind it;
- the README ends with a "not verified" line: what you did not run, what is statistically thin (n, one seed, one model), what
  needs a human decision.

## 5. Hand-off
Finish with: the folder path, the step table (one line each, with the step's RUN ids so the user can pull any run from the
database with `protops run status RUN-n` or `protops run result RUN-n`), the answer in one or two sentences, the weakest point of the
evidence, and the best way to review: "read `README.md`, then each `NN_*/step.md`, open `plots/`, and re-run `run.sh` of
the step you doubt". Do not claim a result "works" beyond what the downloaded data shows.

## Examples of questions this fits
- "Do ESM-IF designs for backbone X score better under ESM2 than ProteinMPNN's?" (generate with two models → score both with one → compare.)
- "Which point mutations of protein P does ESM2 consider least plausible?" (score a mutant set → per-position heatmap → rank.)
- "Does temperature change design diversity?" (same input, `--param temperature=` sweep → diversity/score plots.)
