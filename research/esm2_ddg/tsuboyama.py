"""Reading the Tsuboyama 2023 ΔΔG tables correctly.

Shared by step 01 (survey the ground truth) and step 02 (build the FASTAs), so the parsing rules
live in exactly one place. Nothing here touches protops or a model; it is pure table handling.

Self-check (no pytest needed)::

    pipenv run python research/esm2_ddg/tsuboyama.py

-------------------------------------------------------------------------------------------------
What the file looks like, and the four traps in it
-------------------------------------------------------------------------------------------------
``Tsuboyama2023_Dataset2_Dataset3_20230416.csv`` has one row per measured protein variant. The
columns that matter:

``WT_name``   the reference this row's ΔΔG is measured against, e.g. ``1UBQ.pdb``.
``mut_type``  the mutation(s), e.g. ``A12G`` for a single, ``R14Q:E16Q`` for two, ``wt``,
              or an insertion/deletion label such as ``insG1``.
``aa_seq``    the variant's own amino-acid sequence -- so we never have to apply a mutation by hand.
``ddG_ML``    the paper's ΔΔG in kcal/mol, **relative to WT_name**. Positive = stabilizing.
``dG_ML``     the variant's absolute folding stability. Can be censored as ``'>5'`` or ``'<-1'``.
``deltaG_95CI`` width of the 95% confidence interval on the ΔG fit -- our quality filter.

Trap 1 -- **two kinds of reference.** ``WT_name`` is usually a true wild-type domain
(``1UBQ.pdb``), but it can also be an already-mutated *background* (``1UBQ.pdb_I3A``), on which the
authors ran a second full mutation scan. A row's ΔΔG is relative to *its own* ``WT_name``, so
mixing the two would silently compare against different references. We keep only true wild-type
groups (:func:`is_background` is false).

Trap 2 -- **the wild type is often off-scale.** Very stable domains have ``dG_ML == '>5'``: too
stable for the assay. Then *no* ΔΔG can be computed against them and every ``ddG_ML`` in that group
is ``'-'``. This is why the authors introduced destabilized backgrounds at all. We therefore never
compute ΔΔG ourselves from ``dG_ML`` differences -- we require a numeric ``ddG_ML`` and let the
paper's own value decide what was measurable.

Trap 3 -- **a row with two substitutions is not this research's subject.** The table also holds
multi-substitution variants (``mut_type == 'R14Q:E16Q'``). This research is about **single point
mutations only**, so :func:`iter_variants` defaults to ``max_subs=1`` and counts every
multi-substitution row as dropped, under its own attrition reason, rather than silently ignoring it.
The attrition counter is a result (step 01 reports it), so the exclusion is visible, not implicit.

Trap 4 -- **numbering.** ``mut_type`` positions are 1-based into ``aa_seq``. We do not take that on
faith: :func:`reference_from_rows` reconstructs the reference sequence from the wild-type residues
named in the labels and cross-checks it against the variant sequences, so a frame shift cannot pass.

Trap 5 -- **"substitutions" that substitute nothing, which hide real singles.** The table contains
labels such as ``R15Q:T36T``: the second part names the residue the wild type already has, so the
molecule is a **single** mutant wearing a two-substitution label. 15,665 rows are like this, and a
further 456 (where every part is a no-op) are really the wild type. This matters directly to a
singles-only research: judging a label by its shape alone would throw 15,665 genuine single mutants
away as "doubles". :func:`parse_mut_type` therefore **drops no-op substitutions and classifies by
what is left**, returning None when nothing remains, so those rows are correctly admitted as the
singles they physically are.
"""

from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

AA = "ACDEFGHIKLMNPQRSTVWY"
SUB_RE = re.compile(rf"^([{AA}])(\d+)([{AA}])$")
PDB_ID_RE = re.compile(r"^[0-9][A-Za-z0-9]{3}\.pdb$")

#: Class boundaries in kcal/mol. Neutral is |ΔΔG| < NEUTRAL_BAND.
NEUTRAL_BAND = 0.5
#: Rows with a ΔG confidence interval wider than this are dropped as too uncertain to classify.
MAX_CI_WIDTH = 0.5

__all__ = [
    "AA", "NEUTRAL_BAND", "MAX_CI_WIDTH", "Sub", "parse_mut_type", "is_background",
    "base_domain", "is_natural", "classify", "num", "reference_from_rows",
    "iter_variants", "Variant",
]


@dataclass(frozen=True)
class Sub:
    """One substitution: wild-type residue, 1-based position, mutant residue."""

    wt: str
    pos: int
    mut: str

    def __str__(self) -> str:
        return f"{self.wt}{self.pos}{self.mut}"


@dataclass
class Variant:
    """One usable measured variant."""

    domain: str
    mut_type: str
    subs: tuple[Sub, ...]
    ddg: float
    aa_seq: str
    ci: float | None
    #: The paper's own ``Stabilizing_mut`` annotation (True / False / None when absent). Step 01
    #: uses it as an independent witness for the ΔΔG sign convention.
    stabilizing_flag: bool | None = None

    @property
    def n_sub(self) -> int:
        return len(self.subs)

    @property
    def cls(self) -> str:
        return classify(self.ddg)


def num(s) -> float | None:
    """``float(s)`` or None. The tables use ``'-'``, ``''``, ``'>5'`` and ``'<-1'`` as sentinels."""
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def parse_mut_type(mut_type: str) -> tuple[Sub, ...] | None:
    """Parse ``'A12G'`` or ``'R14Q:E16Q'`` into the substitutions that actually change something.

    Returns None for anything that is not a pure set of substitutions -- ``wt``, insertions
    (``insG1``), deletions, or any label with an unexpected shape. Returning None rather than
    raising keeps the caller's loop simple: these rows are skipped, not errors.

    **No-op substitutions are dropped** (trap 5 above). ``T36T`` names the residue the wild type
    already has, so it changes no molecule and contributes nothing to any score; a label is
    classified by the substitutions that remain once those are removed. A label made entirely of
    no-ops describes the wild type and returns None, like ``wt`` itself.

    >>> parse_mut_type("A12G")
    (Sub(wt='A', pos=12, mut='G'),)
    >>> [str(s) for s in parse_mut_type("R14Q:E16Q")]
    ['R14Q', 'E16Q']
    >>> parse_mut_type("wt") is None and parse_mut_type("insG1") is None
    True

    A two-substitution label with one no-op half is a single, and must be counted as one:

    >>> [str(s) for s in parse_mut_type("R15Q:T36T")]
    ['R15Q']
    >>> parse_mut_type("T36T") is None, parse_mut_type("T36T:K40K") is None
    (True, True)
    """
    if not mut_type:
        return None
    subs = []
    for part in mut_type.split(":"):
        m = SUB_RE.match(part)
        if not m:
            return None
        subs.append(Sub(m.group(1), int(m.group(2)), m.group(3)))
    # A label naming the same position twice is contradictory; refuse it.
    if len({s.pos for s in subs}) != len(subs):
        return None
    # Drop the parts that substitute a residue for itself, then classify by what is left.
    effective = tuple(s for s in subs if s.wt != s.mut)
    return effective or None


def is_background(wt_name: str) -> bool:
    """True if this reference is itself a mutant of a domain (``'1UBQ.pdb_I3A'``).

    >>> is_background("1UBQ.pdb"), is_background("1UBQ.pdb_I3A")
    (False, True)
    """
    return wt_name.partition(".pdb")[2] != ""


def base_domain(wt_name: str) -> str:
    """The domain a reference belongs to.

    >>> base_domain("1UBQ.pdb_I3A")
    '1UBQ.pdb'
    """
    head, sep, _ = wt_name.partition(".pdb")
    return head + sep if sep else wt_name


def is_natural(wt_name: str) -> bool:
    """True for a real Protein Data Bank entry id, False for a de novo designed library member.

    Natural domains are named by their 4-character PDB id (a digit then three alphanumerics).
    The designed ones carry library names instead (``EEHEE_rd4_0363.pdb``, ``r12_757_TrROS_Hall.pdb``,
    ``EA|run2_0325_0005.pdb``). ESM-2 is trained on natural sequences, so this research keeps to
    natural domains and this predicate is what enforces that.

    >>> is_natural("1UBQ.pdb"), is_natural("EEHEE_rd4_0363.pdb"), is_natural("EA|run2_0001.pdb")
    (True, False, False)
    """
    return bool(PDB_ID_RE.match(base_domain(wt_name)))


def classify(ddg: float, band: float = NEUTRAL_BAND) -> str:
    """ΔΔG (kcal/mol) to ``'stabilizing' | 'neutral' | 'destabilizing'``.

    Positive ΔΔG is stabilizing in this dataset's convention -- a fact step 01 proves from the
    data rather than assuming.

    >>> classify(1.2), classify(0.0), classify(-2.0), classify(0.5)
    ('stabilizing', 'neutral', 'destabilizing', 'stabilizing')
    """
    if ddg >= band:
        return "stabilizing"
    if ddg <= -band:
        return "destabilizing"
    return "neutral"


def reference_from_rows(
    rows: list[tuple[tuple[Sub, ...], str]],
) -> tuple[str | None, list[str]]:
    """Reconstruct a domain's reference (wild-type) sequence and validate the numbering.

    This is the numbering gate. Instead of trusting that ``mut_type`` is 1-based into ``aa_seq``,
    we rebuild the reference two independent ways and require them to agree:

    1. **From the labels.** Every ``A12G`` asserts "the reference has A at position 12".
    2. **From the sequences.** A variant's ``aa_seq`` equals the reference except at its own
       mutated positions, so for any position, the residues seen across variants *not* mutated
       there must all agree -- and that residue is the reference's.

    ``rows`` is ``[(subs, aa_seq), ...]`` for one reference group. Returns
    ``(reference_sequence_or_None, problems)``; a non-empty ``problems`` list means the group
    failed validation and must be dropped.

    >>> ref, probs = reference_from_rows([
    ...     ((Sub("A", 1, "G"),), "GCD"),
    ...     ((Sub("C", 2, "W"),), "AWD"),
    ... ])
    >>> ref, probs
    ('ACD', [])

    A label disagreeing with the sequences is caught:

    >>> _, probs = reference_from_rows([
    ...     ((Sub("A", 1, "G"),), "GCD"),
    ...     ((Sub("Q", 2, "W"),), "AWD"),
    ... ])
    >>> probs
    ['position 2: label says Q, sequences say C']
    """
    problems: list[str] = []
    if not rows:
        return None, ["no rows"]

    lengths = Counter(len(seq) for _, seq in rows)
    length = lengths.most_common(1)[0][0]
    rows = [(s, q) for s, q in rows if len(q) == length]
    if not rows:
        return None, ["no rows at the modal length"]

    # (2) consensus from the sequences, over variants not mutated at that position
    from_seq: list[Counter] = [Counter() for _ in range(length)]
    for subs, seq in rows:
        touched = {s.pos - 1 for s in subs}
        for i, ch in enumerate(seq):
            if i not in touched:
                from_seq[i][ch] += 1

    # (1) what the labels claim
    from_label: dict[int, Counter] = defaultdict(Counter)
    for subs, _ in rows:
        for s in subs:
            if not 1 <= s.pos <= length:
                problems.append(f"position {s.pos} outside 1..{length}")
                continue
            from_label[s.pos - 1][s.wt] += 1
    if problems:
        return None, problems[:5]

    ref = []
    for i in range(length):
        seq_vote = from_seq[i].most_common(1)[0][0] if from_seq[i] else None
        lab_vote = from_label[i].most_common(1)[0][0] if from_label.get(i) else None
        if seq_vote and lab_vote and seq_vote != lab_vote:
            problems.append(f"position {i + 1}: label says {lab_vote}, sequences say {seq_vote}")
        ref.append(lab_vote or seq_vote or "X")

    if problems:
        return None, problems[:5]
    return "".join(ref), []


def iter_variants(
    path: str,
    *,
    natural_only: bool = True,
    exclude_backgrounds: bool = True,
    max_subs: int = 1,
    max_ci: float | None = MAX_CI_WIDTH,
    domains: set[str] | None = None,
):
    """Stream usable :class:`Variant` rows, plus a counter explaining every row dropped.

    Yields ``(variant, None)`` per kept row and finally ``(None, attrition_counter)`` so the caller
    can report exactly where the rows went -- attrition is a result, not a detail.

    The filters, in the order applied: reference kind (background / designed), mutation shape
    (``wt``/indel/too many substitutions), ΔΔG measurability (numeric ``ddG_ML``), sequence present,
    and confidence-interval width.
    """
    drops: Counter = Counter()
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            wtn = row["WT_name"]
            if exclude_backgrounds and is_background(wtn):
                drops["reference is a mutated background"] += 1
                continue
            if natural_only and not is_natural(wtn):
                drops["designed (not a PDB-id domain)"] += 1
                continue
            if domains is not None and wtn not in domains:
                drops["domain not selected"] += 1
                continue
            subs = parse_mut_type(row["mut_type"])
            if subs is None:
                drops["not a pure substitution (wt / indel / other)"] += 1
                continue
            if len(subs) > max_subs:
                drops[f"more than {max_subs} substitutions"] += 1
                continue
            ddg = num(row["ddG_ML"])
            if ddg is None:
                drops["ddG_ML not measurable (reference off-scale or fit failed)"] += 1
                continue
            seq = row["aa_seq"]
            if not seq:
                drops["no aa_seq"] += 1
                continue
            ci = num(row["deltaG_95CI"])
            if max_ci is not None and (ci is None or ci >= max_ci):
                drops[f"confidence interval missing or >= {max_ci}"] += 1
                continue
            flag = {"True": True, "False": False}.get((row.get("Stabilizing_mut") or "").strip())
            drops["KEPT"] += 1
            yield Variant(wtn, row["mut_type"], subs, ddg, seq, ci, flag), None
    yield None, drops


# ------------------------------------------------------------------------------------------------
# Self-check
# ------------------------------------------------------------------------------------------------
def _self_check() -> int:
    import doctest

    fails = 0
    res = doctest.testmod(verbose=False)
    print(f"doctests: {res.attempted - res.failed}/{res.attempted} passed")
    fails += res.failed

    def check(name, got, want):
        ok = got == want
        print(f"  {'ok  ' if ok else 'FAIL'}  {name}: got {got!r}, want {want!r}")
        return 0 if ok else 1

    print("parse_mut_type")
    fails += check("triple parses", len(parse_mut_type("A1G:C2W:D3E") or ()), 3)
    fails += check("lowercase rejected", parse_mut_type("a1g"), None)
    fails += check("no position rejected", parse_mut_type("AG"), None)
    fails += check("repeated position rejected", parse_mut_type("A1G:A1W"), None)
    fails += check("bad residue letter rejected", parse_mut_type("B1G"), None)
    fails += check("empty rejected", parse_mut_type(""), None)
    # trap 5: no-op substitutions must not inflate the mutation count
    fails += check("no-op alone is the wild type", parse_mut_type("T36T"), None)
    fails += check("no-op pair is the wild type", parse_mut_type("T36T:K40K"), None)
    fails += check("two-sub label with one no-op is a SINGLE", len(parse_mut_type("R15Q:T36T") or ()), 1)
    fails += check("the surviving sub is the real one",
                   str(parse_mut_type("R15Q:T36T")[0]), "R15Q")
    fails += check("two real substitutions stay two", len(parse_mut_type("R15Q:T36A") or ()), 2)
    fails += check("no-op in a triple leaves two",
                   len(parse_mut_type("A1G:C2C:D3E") or ()), 2)

    print("is_natural")
    for n, want in [("1UBQ.pdb", True), ("5XR0.pdb", True), ("6IWS.pdb", True),
                    ("EEHEE_rd4_0363.pdb", False), ("r12_757_TrROS_Hall.pdb", False),
                    ("EA|run2_0325_0005.pdb", False), ("1UBQ.pdb_I3A", True)]:
        fails += check(f"{n}", is_natural(n), want)

    print("classify (band edges)")
    fails += check("exactly +band", classify(0.5), "stabilizing")
    fails += check("exactly -band", classify(-0.5), "destabilizing")
    fails += check("just inside", classify(0.49), "neutral")
    fails += check("custom band", classify(0.8, band=1.0), "neutral")

    print("reference_from_rows")
    # A realistic group: 6-residue reference, singles and one two-substitution row (which
    # reference_from_rows still uses for its consensus), reference never observed itself.
    ref_true = "MQIFVK"
    rows = []
    for pos, mut in [(1, "A"), (3, "A"), (6, "A")]:
        seq = list(ref_true); seq[pos - 1] = mut
        rows.append(((Sub(ref_true[pos - 1], pos, mut),), "".join(seq)))
    seq = list(ref_true); seq[1] = "A"; seq[4] = "G"
    rows.append(((Sub("Q", 2, "A"), Sub("V", 5, "G")), "".join(seq)))
    got, probs = reference_from_rows(rows)
    fails += check("reconstructs reference", got, ref_true)
    fails += check("no problems", probs, [])

    # An off-by-one frame must be caught, not silently accepted: keep the same variant sequences
    # but write each label's wild-type residue as the one from the *next* position.
    shifted = []
    for subs, seq in rows:
        bad = tuple(Sub(ref_true[s.pos], s.pos, s.mut) for s in subs if s.pos < len(ref_true))
        if bad:
            shifted.append((bad, seq))
    _, probs = reference_from_rows(shifted)
    fails += check("off-by-one frame rejected", bool(probs), True)

    fails += check("empty group", reference_from_rows([])[1], ["no rows"])

    print()
    print("all checks passed" if not fails else f"{fails} CHECK(S) FAILED")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(_self_check())
