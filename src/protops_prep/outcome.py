"""How a run's bleaching outcome (`RUN.prep`) reads to a person: the one-line summary in
`protops run status` and the report, and the per-input lines in the run log.

The outcome is `{"recipe": [...], "notes": {input: [notes]}, "skipped": [{"input", "step", "reason"}]}`.
Each shard bleaches its own items when it starts: the run holds the recipe
(`RUN.prep`), each shard its notes and skips (`RUN_SHARD.prep`), and `merge` puts them together. Runs from older versions
hold the whole outcome on the run.

Example:
    >>> prep = {"recipe": [{"step": "drop_water"}], "notes": {"STR-31": ["drop_water: removed 3 HOH"]},
    ...         "skipped": [{"input": "SEQ-9", "step": "reject_outside_alphabet", "reason": "X at position 6 …"}]}
    >>> summary(prep)
    'drop_water; 1 input skipped'
    >>> detail_lines(prep)
    ['STR-31: drop_water: removed 3 HOH', 'SEQ-9 skipped by reject_outside_alphabet: X at position 6 …']
"""


def merge(run_prep: dict | None, shard_preps: list[dict | None]) -> dict | None:
    """One outcome for a run: its recipe, and its shards' notes and skips, in shard order. None
    until a recipe ran (no shard has started yet, or the run has no inputs).

    Example:
        >>> merge({"overrides": {}, "recipe": [{"step": "strip_gaps"}]},
        ...       [{"notes": {}, "skipped": [{"input": "SEQ-9", "step": "max_length", "reason": "…"}], "sent": 3}])
        {'recipe': [{'step': 'strip_gaps'}], 'notes': {}, 'skipped': [{'input': 'SEQ-9', ...}], 'sent': 3}
    """
    if run_prep and "notes" in run_prep:  # a run from older versions: bleached whole, at submit
        return run_prep
    recipe = (run_prep or {}).get("recipe")
    done = [p for p in shard_preps if p is not None]
    if recipe is None and not done:
        return None
    notes = {label: lines for p in done for label, lines in (p.get("notes") or {}).items()}
    skipped = [entry for p in done for entry in p.get("skipped") or []]
    return {"recipe": recipe, "notes": notes, "skipped": skipped, "sent": sum(p.get("sent", 0) for p in done)}


def summary(prep: dict) -> str:
    """The effective recipe as `step → step`, and how many inputs it skipped."""
    steps = " → ".join(entry["step"] for entry in prep.get("recipe") or []) or "none"
    skipped = len(prep.get("skipped") or [])
    return steps + (f"; {skipped} input{'s' * (skipped != 1)} skipped" if skipped else "")


def detail_lines(prep: dict) -> list[str]:
    """One line per change to an input, then one per skipped input with its reason."""
    lines = [f"{label}: {note}" for label, notes in (prep.get("notes") or {}).items() for note in notes]
    lines += [f"{s['input']} skipped by {s['step']}: {s['reason']}" for s in prep.get("skipped") or []]
    return lines


def preview_text(prep: dict, sent: int) -> str:
    """What `protops run prep` prints: the recipe, one line per change or skip, and how many inputs would be sent.

    Example:
        >>> print(preview_text({"recipe": [{"step": "drop_water"}], "notes": {"STR-31": ["drop_water: removed 3 HOH"]}, "skipped": []}, 1))
        recipe: drop_water
          STR-31: drop_water: removed 3 HOH
        1 of 1 input would be sent
    """
    total = sent + len(prep["skipped"])
    lines = [f"recipe: {summary(prep)}", *(f"  {line}" for line in detail_lines(prep) or ["nothing to change"])]
    return "\n".join([*lines, f"{sent} of {total} input{'s' * (total != 1)} would be sent"])
