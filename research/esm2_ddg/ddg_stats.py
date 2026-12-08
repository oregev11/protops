"""Rank statistics for the ESM-2 / ΔΔG research, implemented on numpy alone.

Why this file exists: the project Pipfile ships pandas, numpy, matplotlib and biopython, but **not**
scipy or scikit-learn, and the research skill says to work with what the Pipfile has rather than
install around it. Everything this research needs (Spearman, Pearson, ROC-AUC, bootstrap intervals)
is a rank computation, so it is short and explicit here instead.

Every function takes 1-D array-likes and ignores nothing: filter your NaNs before calling.

Self-check (no pytest needed, runs in a second)::

    pipenv run python research/esm2_ddg/ddg_stats.py

That compares each function against values worked out by hand or by the closed-form identity it
should satisfy, and exits non-zero if any disagree.
"""

from __future__ import annotations

import numpy as np

__all__ = [
    "rankdata",
    "pearson",
    "spearman",
    "roc_auc",
    "bootstrap_ci",
    "spearman_ci",
]


def rankdata(x) -> np.ndarray:
    """Ranks of ``x``, 1-based, with **ties averaged** (the 'average' method).

    Ties must be averaged rather than broken arbitrarily, because ΔΔG tables contain repeated
    values and an arbitrary tie-break would make the correlation depend on row order.

    >>> rankdata([10, 20, 20, 30]).tolist()
    [1.0, 2.5, 2.5, 4.0]
    """
    x = np.asarray(x, dtype=float)
    n = x.size
    order = np.argsort(x, kind="mergesort")  # stable, so equal values stay in input order
    ranks = np.empty(n, dtype=float)
    ranks[order] = np.arange(1, n + 1, dtype=float)

    # Average the ranks within each run of equal values.
    sorted_x = x[order]
    start = 0
    for i in range(1, n + 1):
        if i == n or sorted_x[i] != sorted_x[start]:
            if i - start > 1:
                ranks[order[start:i]] = ranks[order[start:i]].mean()
            start = i
    return ranks


def pearson(x, y) -> float:
    """Pearson product-moment correlation: the ordinary straight-line correlation.

    Returns NaN if either input has zero variance (then the correlation is undefined, not 0).
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    if x.size < 2 or x.std() == 0 or y.std() == 0:
        return float("nan")
    return float(np.corrcoef(x, y)[0, 1])


def spearman(x, y) -> float:
    """Spearman rank correlation: Pearson applied to the averaged ranks.

    This is the headline metric of the research. It asks only whether the two quantities *order*
    the mutations the same way, which is the right question when one is in log-probability units
    and the other in kcal/mol.
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    if x.size < 2:
        return float("nan")
    return pearson(rankdata(x), rankdata(y))


def roc_auc(scores, labels) -> float:
    """Area under the ROC curve, from ranks (the Mann-Whitney U identity).

    ``labels`` is a boolean / 0-1 array marking the positive class. ``scores`` is ranked so that
    **higher = more likely positive**; flip the sign of your score if your convention is the
    opposite. Ties contribute 0.5, which the averaged ranks handle for free.

    Returns NaN if either class is empty (an AUC needs both).
    """
    scores = np.asarray(scores, dtype=float)
    labels = np.asarray(labels).astype(bool)
    n_pos = int(labels.sum())
    n_neg = int((~labels).sum())
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    r = rankdata(scores)
    # Sum of ranks of the positives, de-biased by the best possible rank sum for n_pos items.
    return float((r[labels].sum() - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg))


def bootstrap_ci(
    fn,
    *arrays,
    n_boot: int = 2000,
    alpha: float = 0.05,
    seed: int = 0,
) -> tuple[float, float]:
    """Percentile bootstrap confidence interval for ``fn(*arrays)``.

    Resamples *observations* (the same row indices across every array, so pairings are kept) with
    replacement ``n_boot`` times and returns the (alpha/2, 1-alpha/2) percentiles.

    ``seed`` is fixed so a re-run of the research reproduces the interval exactly.
    """
    arrays = [np.asarray(a) for a in arrays]
    n = arrays[0].size
    if n < 3:
        return (float("nan"), float("nan"))
    rng = np.random.default_rng(seed)
    vals = np.empty(n_boot, dtype=float)
    for b in range(n_boot):
        idx = rng.integers(0, n, size=n)
        vals[b] = fn(*[a[idx] for a in arrays])
    vals = vals[np.isfinite(vals)]
    if vals.size == 0:
        return (float("nan"), float("nan"))
    return (
        float(np.percentile(vals, 100 * alpha / 2)),
        float(np.percentile(vals, 100 * (1 - alpha / 2))),
    )


def spearman_ci(x, y, **kw) -> tuple[float, float, float]:
    """``(rho, lo, hi)`` — Spearman with its bootstrap interval, the pairing shorthand."""
    return (spearman(x, y), *bootstrap_ci(spearman, np.asarray(x), np.asarray(y), **kw))


# --------------------------------------------------------------------------------------------
# Self-check: `pipenv run python research/esm2_ddg/ddg_stats.py`
# --------------------------------------------------------------------------------------------
def _self_check() -> int:
    failures: list[str] = []

    def check(name: str, got, want, tol: float = 1e-9) -> None:
        ok = (
            np.allclose(got, want, atol=tol, equal_nan=True)
            if np.ndim(got) or np.ndim(want)
            else (
                (np.isnan(got) and np.isnan(want))
                or abs(float(got) - float(want)) <= tol
            )
        )
        def brief(v):
            """Keep the log readable: summarise arrays instead of dumping 500 numbers."""
            arr = np.asarray(v)
            if arr.ndim and arr.size > 6:
                return f"<{arr.size} values, first {np.array2string(arr[:3], precision=4)}…>"
            return v

        print(f"  {'ok  ' if ok else 'FAIL'}  {name}: got {brief(got)}, want {brief(want)}")
        if not ok:
            failures.append(name)

    print("rankdata")
    check("no ties", rankdata([10, 30, 20]), [1.0, 3.0, 2.0])
    check("averaged ties", rankdata([10, 20, 20, 30]), [1.0, 2.5, 2.5, 4.0])
    check("all equal", rankdata([5, 5, 5]), [2.0, 2.0, 2.0])

    print("pearson")
    check("perfect +", pearson([1, 2, 3, 4], [2, 4, 6, 8]), 1.0)
    check("perfect -", pearson([1, 2, 3, 4], [8, 6, 4, 2]), -1.0)
    check("zero variance -> nan", pearson([1, 1, 1], [1, 2, 3]), float("nan"))

    print("spearman")
    # Monotone but curved: Spearman sees 1.0 where Pearson does not.
    x = [1, 2, 3, 4, 5]
    y = [1, 4, 9, 16, 25]
    check("monotone nonlinear = 1", spearman(x, y), 1.0)
    check("pearson on same < 1", pearson(x, y) < 1.0, True)
    # Textbook worked example: ranks 1..5 vs a single adjacent swap.
    # d = [0,0,0,1,-1] -> sum d^2 = 2 -> rho = 1 - 6*2/(5*24) = 0.9
    check("one adjacent swap", spearman([1, 2, 3, 4, 5], [1, 2, 3, 5, 4]), 0.9)

    print("roc_auc")
    check("perfect separation", roc_auc([0.1, 0.2, 0.8, 0.9], [0, 0, 1, 1]), 1.0)
    check("inverted", roc_auc([0.9, 0.8, 0.2, 0.1], [0, 0, 1, 1]), 0.0)
    check("all tied = 0.5", roc_auc([0.5, 0.5, 0.5, 0.5], [0, 0, 1, 1]), 0.5)
    check("one class -> nan", roc_auc([0.1, 0.2], [1, 1]), float("nan"))
    # Hand-computable: scores 1,2,3 with labels 0,1,0 -> positive beats 1 of 2 negatives.
    check("partial", roc_auc([1, 2, 3], [0, 1, 0]), 0.5)
    # AUC must equal the Mann-Whitney identity on random data.
    rng = np.random.default_rng(7)
    s = rng.normal(size=200)
    lab = rng.integers(0, 2, size=200).astype(bool)
    u = sum(
        (1.0 if a > b else 0.5 if a == b else 0.0) for a in s[lab] for b in s[~lab]
    ) / (lab.sum() * (~lab).sum())
    check("matches brute-force U", roc_auc(s, lab), u, tol=1e-12)

    print("bootstrap_ci")
    # A perfect correlation has a degenerate interval: every resample is still perfect.
    lo, hi = bootstrap_ci(spearman, np.arange(50.0), np.arange(50.0), n_boot=200, seed=1)
    check("perfect corr -> [1,1]", (lo, hi), (1.0, 1.0))
    # The interval must bracket the point estimate for a noisy but real correlation.
    xs = rng.normal(size=300)
    ys = xs + rng.normal(size=300)
    rho, lo, hi = spearman_ci(xs, ys, n_boot=300, seed=2)
    check("CI brackets rho", lo <= rho <= hi, True)
    check("CI is nondegenerate", hi - lo > 0.01, True)
    check("determinism", spearman_ci(xs, ys, n_boot=300, seed=2), (rho, lo, hi))

    # ---- cross-validation against the reference implementations -----------------------------
    # scipy and scikit-learn are in the Pipfile, but this module deliberately does not import
    # them at runtime: the headline numbers of the research stay computable from numpy alone.
    # Here we check that "computable from numpy alone" does not mean "subtly different", by
    # comparing against the reference implementations on random data including heavy ties.
    print("cross-check against scipy / scikit-learn")
    try:
        from scipy.stats import pearsonr, spearmanr  # type: ignore
        from scipy.stats import rankdata as sp_rankdata  # type: ignore
        from sklearn.metrics import roc_auc_score  # type: ignore
    except ImportError as exc:  # pragma: no cover - only if the Pipfile changes
        print(f"  SKIPPED (not installed: {exc})")
    else:
        rng2 = np.random.default_rng(1234)
        for label, xs2, ys2 in [
            ("continuous", rng2.normal(size=500), rng2.normal(size=500)),
            ("correlated", (z := rng2.normal(size=500)), z * 0.7 + rng2.normal(size=500) * 0.7),
            # heavy ties are the case a hand-rolled rank function is most likely to get wrong
            ("heavy ties", rng2.integers(0, 4, size=500).astype(float),
             rng2.integers(0, 3, size=500).astype(float)),
        ]:
            check(f"rankdata [{label}]", rankdata(xs2), sp_rankdata(xs2), tol=1e-12)
            check(f"spearman [{label}]", spearman(xs2, ys2),
                  spearmanr(xs2, ys2).statistic, tol=1e-10)
            check(f"pearson  [{label}]", pearson(xs2, ys2),
                  pearsonr(xs2, ys2).statistic, tol=1e-10)
        for label, n in [("balanced", 400), ("rare positives", 400)]:
            sc = rng2.normal(size=n)
            lb = (rng2.random(n) < (0.5 if label == "balanced" else 0.03))
            if lb.sum() == 0 or lb.all():
                continue
            check(f"roc_auc  [{label}]", roc_auc(sc, lb), roc_auc_score(lb, sc), tol=1e-12)
        # ties in the score are where the 0.5 credit rule matters
        sc = rng2.integers(0, 5, size=400).astype(float)
        lb = rng2.random(400) < 0.4
        check("roc_auc  [tied scores]", roc_auc(sc, lb), roc_auc_score(lb, sc), tol=1e-12)

    print()
    if failures:
        print(f"{len(failures)} CHECK(S) FAILED: {', '.join(failures)}")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(_self_check())
