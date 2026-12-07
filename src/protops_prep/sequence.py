"""Sequence bleaching steps: make a residue string readable by a model.

The rule: **nothing is changed silently**. `strip_gaps` only removes characters
that aren't residues (whitespace, alignment gaps, a stop sign); a letter the model
can't read is never deleted or replaced, the item is skipped instead, naming the
letter and its position.

Example:
    >>> strip_gaps("mkt-ay\\n*")
    ('MKTAY', 'removed 1 gap, 1 stop (*), 1 whitespace; uppercased')
    >>> reject_outside_alphabet("MKTAYX")
    Traceback (most recent call last):
    Rejected: X at position 6 is not in the model's alphabet (ACDEFGHIKLMNPQRSTVWY)
"""

from protops_core import STANDARD_AMINO_ACIDS
from protops_prep.registry import Rejected, step

GAPS = "-."


@step("strip_gaps", kind="sequence")
def strip_gaps(text: str) -> tuple[str, str | None]:
    """Remove whitespace, alignment gaps (`-`, `.`) and a trailing stop (`*`), and uppercase."""
    gaps = sum(text.count(g) for g in GAPS)
    spaces = sum(c.isspace() for c in text)
    cleaned = "".join(c for c in text if c not in GAPS and not c.isspace())
    stop = cleaned.endswith("*")
    cleaned = cleaned.removesuffix("*")

    removed = [f"{gaps} gap{'s' * (gaps > 1)}"] if gaps else []
    removed += ["1 stop (*)"] if stop else []
    removed += [f"{spaces} whitespace"] if spaces else []
    changes = [f"removed {', '.join(removed)}"] if removed else []
    changes += ["uppercased"] if cleaned != cleaned.upper() else []
    return cleaned.upper(), "; ".join(changes) or None


@step("reject_outside_alphabet", kind="sequence")
def reject_outside_alphabet(text: str, alphabet: str = STANDARD_AMINO_ACIDS) -> tuple[str, str | None]:
    """Skip the item if a letter isn't in `alphabet`, naming it and its position (it never deletes or changes one)."""
    allowed = set(alphabet)
    for position, residue in enumerate(text, start=1):
        if residue not in allowed:
            raise Rejected(f"{residue} at position {position} is not in the model's alphabet ({alphabet})")
    return text, None


@step("max_length", kind="sequence")
def max_length(text: str, limit: int = 1022) -> tuple[str, str | None]:
    """Skip sequences longer than `limit` residues (the model's maximum input)."""
    if len(text) > limit:
        raise Rejected(f"{len(text)} residues is longer than the model's limit of {limit}")
    return text, None
