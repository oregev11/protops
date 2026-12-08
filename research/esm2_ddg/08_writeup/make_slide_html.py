"""08 · Build the one-slide abstract as HTML (deliverable 2 of the brief, presentation version).

Run via ``run.sh``. Writes ``plots/abstract_slide.html``: one self-contained 1920x1080 page that
carries the whole research -- question, data, the three findings, the failure mode and the verdict --
for someone who will never open the report.

Why HTML and not a PNG
----------------------
This replaces the earlier matplotlib ``make_slide.py``, which drew the same slide into a PNG. HTML
gives real typography, proper cards and charts drawn at exact pixel positions instead of inside
matplotlib axes. Open it in a browser to present it, and use the browser's own Print -> Save as PDF
when a file is needed. ``plots/abstract_slide.png`` still exists, because markdown cannot embed a
web page, but it is now a *screenshot of this page* taken by ``run.sh``, never a second drawing --
so the two cannot drift apart.

**Every number from the analysis is read from the steps' own JSON summaries**, never typed in here,
so the page cannot drift from the research. What *is* typed in is the narrative and the constants
that are not analysis output: headings, axis labels, the verdict sentences, ``650M``, ``<= 72
residues`` and the ``RUN-50 ... RUN-85`` range.

Reads
  ``data/correlation_summary.json``     step 04 -- pooled / within / between rho, the decile curve
  ``data/classification_summary.json``  step 05 -- per-class AUC, top-K precision with intervals
  ``data/position_summary.json``        step 06 -- per-position agreement, the tag artefact
  ``data/tag_summary.json``             step 07 -- the tag sweep's null result
  ``data/scored_mutations.csv``         step 03 -- per-domain rho, for panel 1's distribution strip
(``run.sh`` copies each of these in from the step that produced it.)

Layout, and why it is this way::

    +--------------------------------------------------------------------------+
    | title . question                                     provenance          |
    | 37,373 . 34 . 650M . 0 structures          (the scale, as chips)         |
    +----------------+----------------------+----------------------------------+
    | (1) WITHIN vs  | (2) IT RANKS, ALL    | (3) IT FILTERS                   |
    |     BETWEEN    |     THE WAY DOWN     |     top-K precision + intervals  |
    |     + the 34   |     decile curve     |                                  |
    |     domains    |                      |                                  |
    +----------------+----------------------+----------------------------------+
    | (4) one named failure mode (the His-tag)        | (5) VERDICT            |
    +--------------------------------------------------------------------------+

Panel (1) leads because it is the finding: the pooled correlation everyone would quote is a mixture
of a real within-protein signal and a null between-protein one. Panel (3) is the *operational*
number -- AUC says "weak classifier", top-K says "useful filter", and the second is what a user
experiences. Panel (2) supports (3) by showing the ranking improves along its whole length rather
than only on average. The decile curve is deliberately NOT the hero: its top decile is still
destabilizing on average, so on its own it would oversell the head of the ranking.

Sections: 1. read the steps' summaries . 2. small SVG helpers . 3-7. one function per panel .
8. the page shell and the stylesheet . 9. assemble and write.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

# The research's own statistics helpers live at the root of research/esm2_ddg/. `python -I`
# (which run.sh uses) ignores PYTHONPATH, so the path is added explicitly, exactly as the
# analyze.py of each step does.
RESEARCH_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RESEARCH_ROOT))

from ddg_stats import spearman  # noqa: E402

# ---------------------------------------------------------------------------------------------
# 1. The palette.
#
# Dark slate ground, one green for "this is the real signal", one coral for "this is the null
# result or the failure", one blue for everything neutral. The accent colours are spent only on
# the things that need explaining, so the eye lands on them first.
# ---------------------------------------------------------------------------------------------
INK = "#eef3fb"        # primary text
DIM = "#93a4be"        # secondary text
FAINT = "#5d6f8c"      # axis lines, tick labels
GREEN = "#3ddc97"      # the within-domain signal
BLUE = "#6aa6ff"       # neutral / pooled
CORAL = "#ff6b6b"      # the null result and the failure mode
AMBER = "#ffc857"      # the base rate / caution line


# ---------------------------------------------------------------------------------------------
# 2. Reading what the steps computed
# ---------------------------------------------------------------------------------------------
def read_summaries(data: Path) -> dict:
    """Every number the page shows, straight from the steps that computed it."""
    out = {}
    for key, name in (("corr", "correlation_summary.json"),
                      ("clf", "classification_summary.json"),
                      ("pos", "position_summary.json"),
                      ("tag", "tag_summary.json")):
        path = data / name
        if not path.exists():
            raise SystemExit(f"missing {path} — run.sh copies it in from its step")
        out[key] = json.loads(path.read_text())
    return out


def per_domain_rho(path: Path) -> list[float]:
    """Spearman rho inside each domain, for panel 1's distribution strip.

    The summary JSON carries only the median and the quartiles of these; the strip wants the 34
    values themselves, so they are recomputed here from the same scored table step 04 used, with
    the same helper (``ddg_stats.spearman``) step 04 used.
    """
    by_domain: dict[str, tuple[list, list]] = defaultdict(lambda: ([], []))
    with path.open(newline="") as handle:
        for row in csv.DictReader(handle):
            if int(row["n_sub"]) != 1:
                continue
            score, ddg = by_domain[row["domain"]]
            score.append(float(row["esm2_mm"]))
            ddg.append(float(row["ddg_kcal_mol"]))
    return sorted(spearman(np.asarray(s), np.asarray(d))
                  for s, d in by_domain.values() if len(s) > 2)


# ---------------------------------------------------------------------------------------------
# 3. Small SVG helpers
#
# Each panel's chart is an <svg> with its own viewBox, so every coordinate below is in that
# panel's own pixel space and nothing has to be guessed against the page layout.
# ---------------------------------------------------------------------------------------------
def num(value: float, spec: str = "+.3f") -> str:
    """Format a number with a real minus sign (U+2212), not a hyphen — it reads as a number."""
    return format(value, spec).replace("-", "\u2212")


def esc(text: str) -> str:
    return html.escape(str(text))


def txt(x: float, y: float, s: str, *, size: float = 13, fill: str = DIM,
        weight: int = 400, anchor: str = "start", opacity: float = 1.0) -> str:
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" '
            f'font-weight="{weight}" text-anchor="{anchor}" opacity="{opacity}">{esc(s)}</text>')


def line(x1: float, y1: float, x2: float, y2: float, *, stroke: str = FAINT,
         width: float = 1, dash: str = "", opacity: float = 1.0) -> str:
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return (f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{stroke}" '
            f'stroke-width="{width}"{d} opacity="{opacity}"/>')


def rect(x: float, y: float, w: float, h: float, *, fill: str, radius: float = 3,
         opacity: float = 1.0) -> str:
    return (f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(w, 0):.1f}" height="{max(h, 0):.1f}" '
            f'rx="{radius}" fill="{fill}" opacity="{opacity}"/>')


# ---------------------------------------------------------------------------------------------
# 4. Panel 1 — the decomposition, and the 34 domains behind it
# ---------------------------------------------------------------------------------------------
def panel_decomposition(corr: dict, rhos: list[float]) -> str:
    within = corr["within_domain"]
    rows = [
        ("between domains", "across proteins", within["rho_between_domains"], CORAL),
        ("pooled", "both at once", corr["pooled"]["spearman"], BLUE),
        ("within a domain", "inside one protein", within["rho_median"], GREEN),
    ]
    w, h = 520, 244
    x0, x1 = 150.0, 492.0          # plot area in x
    # The axis follows the data: the dot strip shows every domain, and the best of them
    # (rho_max) sits above the bars' own values, so a pinned range clips it off the card.
    lo = min(-0.12, min(rhos) - 0.03)
    hi = max(0.66, max(rhos) + 0.04, within["rho_median"] + 0.04)

    def sx(v: float) -> float:
        return x0 + (v - lo) / (hi - lo) * (x1 - x0)

    out = [f'<svg viewBox="0 0 {w} {h}" class="chart">']
    zero = sx(0.0)

    # gridlines, drawn first so the bars sit on top of them
    for tick in (0.0, 0.2, 0.4, 0.6):
        out.append(line(sx(tick), 8, sx(tick), 150, stroke=FAINT, width=1,
                        dash="2 5", opacity=0.45 if tick else 0.9))
        out.append(txt(sx(tick), 166, num(tick, "+.1f").replace("+0.0", "0"), size=12,
                       fill=FAINT, anchor="middle"))

    for i, (label, question, value, colour) in enumerate(rows):
        y = 24 + i * 44
        bar_x, bar_w = (zero, sx(value) - zero) if value >= 0 else (sx(value), zero - sx(value))
        out.append(rect(bar_x, y, bar_w, 22, fill=colour, radius=4, opacity=0.9))
        out.append(txt(138, y + 13, label, size=14, fill=INK, weight=700, anchor="end"))
        out.append(txt(138, y + 28, question, size=10.5, fill=FAINT, anchor="end"))
        # A near-zero bar has no room for a label beside it, so negatives are labelled on
        # the positive side of the zero line, where that row is empty anyway.
        out.append(txt(max(sx(value), zero) + 10, y + 16, num(value), size=17, fill=colour,
                       weight=800, anchor="start"))

    # the 34 domains, each a dot on the same axis, so "median +0.548" is visibly a distribution
    strip_y = 212
    out.append(line(x0, strip_y, x1, strip_y, stroke=FAINT, width=1, opacity=0.5))
    out.append(txt(138, strip_y + 4, f"all {within['n_domains']} domains", size=12, fill=DIM,
                   weight=600, anchor="end"))
    out.append(txt(138, strip_y + 19, "one dot = one protein", size=10.5, fill=FAINT,
                   anchor="end"))
    for rho in rhos:
        colour = CORAL if rho < 0 else GREEN
        out.append(f'<circle cx="{sx(rho):.1f}" cy="{strip_y}" r="4.5" fill="{colour}" '
                   f'opacity="0.55"/>')
    out.append(line(sx(within["rho_median"]), strip_y - 15, sx(within["rho_median"]),
                    strip_y + 15, stroke=INK, width=2))
    out.append(txt(sx(within["rho_median"]), strip_y - 21, "median", size=10.5, fill=INK,
                   weight=700, anchor="middle"))
    out.append("</svg>")
    return "".join(out)


# ---------------------------------------------------------------------------------------------
# 5. Panel 2 — the decile curve
# ---------------------------------------------------------------------------------------------
def panel_deciles(corr: dict) -> str:
    bins = corr["monotonicity"]["bins"]
    w, h = 520, 244
    x0, x1, y0, y1 = 64.0, 500.0, 26.0, 196.0
    lo, hi = -2.25, -0.05

    def sx(d: float) -> float:
        return x0 + (d - 1) / 9 * (x1 - x0)

    def sy(v: float) -> float:
        return y1 - (v - lo) / (hi - lo) * (y1 - y0)

    out = [f'<svg viewBox="0 0 {w} {h}" class="chart">']
    for tick in (-2.0, -1.5, -1.0, -0.5):
        out.append(line(x0, sy(tick), x1, sy(tick), stroke=FAINT, width=1, dash="2 6",
                        opacity=0.35))
        out.append(txt(x0 - 10, sy(tick) + 4, num(tick, ".1f"), size=11.5, fill=FAINT,
                       anchor="end"))

    # the -0.5 line is the class boundary: everything below it is a destabilizing average
    out.append(line(x0, sy(-0.5), x1, sy(-0.5), stroke=AMBER, width=1.5, dash="6 5",
                    opacity=0.8))
    out.append(txt(x0 + 8, sy(-0.5) - 9, "destabilizing threshold", size=11, fill=AMBER))

    pts = [(sx(b["decile"]), sy(b["ddg_mean"])) for b in bins]
    band_hi = " ".join(f"{sx(b['decile']):.1f},{sy(b['ddg_mean'] + 1.96 * b['ddg_sem']):.1f}"
                       for b in bins)
    band_lo = " ".join(f"{sx(b['decile']):.1f},{sy(b['ddg_mean'] - 1.96 * b['ddg_sem']):.1f}"
                       for b in reversed(bins))
    out.append(f'<polygon points="{band_hi} {band_lo}" fill="{GREEN}" opacity="0.18"/>')
    out.append(f'<polyline points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in pts)}" '
               f'fill="none" stroke="{GREEN}" stroke-width="3" stroke-linejoin="round"/>')
    for i, (x, y) in enumerate(pts):
        last = i == len(pts) - 1
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{5.5 if last else 4}" '
                   f'fill="{"#0d1526" if last else GREEN}" stroke="{GREEN}" stroke-width="2.5"/>')

    first, last = bins[0], bins[-1]
    out.append(txt(sx(1) + 10, sy(first["ddg_mean"]) + 5, num(first["ddg_mean"], ".2f"), size=15,
                   fill=INK, weight=800))
    out.append(txt(sx(10), sy(last["ddg_mean"]) - 30, num(last["ddg_mean"], ".2f"), size=15,
                   fill=INK, weight=800, anchor="end"))
    out.append(txt(sx(10), sy(last["ddg_mean"]) - 16, "still destabilizing", size=10.5,
                   fill=CORAL, anchor="end"))

    for d in (1, 5, 10):
        out.append(txt(sx(d), y1 + 20, str(d), size=11.5, fill=FAINT, anchor="middle"))
    out.append(txt((x0 + x1) / 2, y1 + 40, "score decile  (10 = the mutations ESM-2 likes most)",
                   size=11.5, fill=FAINT, anchor="middle"))
    out.append(txt(x0 - 10, y0 - 10, "mean measured ΔΔG (kcal/mol)", size=11.5, fill=FAINT))
    out.append("</svg>")
    return "".join(out)


# ---------------------------------------------------------------------------------------------
# 6. Panel 3 — top-K precision against the base rate
# ---------------------------------------------------------------------------------------------
def panel_topk(clf: dict) -> str:
    top = clf["bands"]["0.5"]["top_k"]["stabilizing"]
    base = top["base_rate"]
    ks = ("50", "100", "500")
    w, h = 520, 244
    y0, y1 = 30.0, 192.0
    hi = 0.52

    def sy(v: float) -> float:
        return y1 - v / hi * (y1 - y0)

    out = [f'<svg viewBox="0 0 {w} {h}" class="chart">']
    for tick in (0.0, 0.2, 0.4):
        out.append(line(70, sy(tick), 500, sy(tick), stroke=FAINT, width=1, dash="2 6",
                        opacity=0.35))
        out.append(txt(60, sy(tick) + 4, f"{tick * 100:.0f}%", size=11.5, fill=FAINT,
                       anchor="end"))

    slot = (500 - 70) / len(ks)
    for i, k in enumerate(ks):
        entry = top["at_k"][k]
        cx = 70 + slot * (i + 0.5)
        bw = 74
        out.append(rect(cx - bw / 2, sy(entry["precision"]), bw,
                        y1 - sy(entry["precision"]), fill=GREEN, radius=5, opacity=0.85))
        # the interval matters more than the bar height, so it is drawn on top in full strength
        out.append(line(cx, sy(entry["ci_lo"]), cx, sy(entry["ci_hi"]), stroke=INK, width=2))
        for end in ("ci_lo", "ci_hi"):
            out.append(line(cx - 9, sy(entry[end]), cx + 9, sy(entry[end]), stroke=INK, width=2))
        out.append(txt(cx, sy(entry["ci_hi"]) - 12, f'{entry["enrichment"]:.1f}×', size=19,
                       fill=INK, weight=800, anchor="middle"))
        out.append(txt(cx, y1 + 22, f"top {k}", size=13, fill=INK, weight=600, anchor="middle"))
        out.append(txt(cx, y1 + 38, f'{entry["hits"]}/{k} stabilizing', size=10.5, fill=FAINT,
                       anchor="middle"))

    out.append(line(70, sy(base), 500, sy(base), stroke=CORAL, width=2, dash="7 5"))
    label = f"base rate {base * 100:.2f}%"      # 3.95%, as steps 05 and the report state it
    out.append(rect(66, sy(base) - 21, 7.0 * len(label) + 12, 17, fill="#101b2d", radius=5,
                    opacity=0.93))
    out.append(txt(72, sy(base) - 9, label, size=12, fill=CORAL, weight=600))
    out.append(txt(70, y0 - 12, "% of the shortlist that is truly stabilizing", size=11.5,
                   fill=FAINT))
    out.append("</svg>")
    return "".join(out)


# ---------------------------------------------------------------------------------------------
# 7. Panel 4 — the named failure mode
# ---------------------------------------------------------------------------------------------
def panel_failure(pos: dict, tag: dict, domain: str) -> str:
    """``domain`` is step 04's worst domain, so the panel and card 4's heading cannot disagree."""
    if domain not in pos:
        raise SystemExit(f"step 04's worst domain is {domain}, which step 06 did not profile — "
                         f"it has {sorted(pos)}. Re-run step 06 for it, or the slide would "
                         f"illustrate a different domain than its own heading names.")
    mch = pos[domain]
    tg = mch["purification_tag"]
    first, last = tg["residues"]
    n_pos = mch["n_positions"]
    w, h = 560, 130

    out = [f'<svg viewBox="0 0 {w} {h}" class="chart">']
    # the sequence as a residue track: the tag is 7 residues of laboratory junk at the front
    track_x, track_w, track_y = 8.0, 544.0, 34.0
    cell = track_w / n_pos
    for i in range(n_pos):
        in_tag = first <= i + 1 <= last
        out.append(rect(track_x + i * cell + 0.6, track_y, cell - 1.2, 20,
                        fill=CORAL if in_tag else BLUE, radius=1.5,
                        opacity=0.95 if in_tag else 0.3))
    tag_w = cell * last
    out.append(line(track_x, track_y - 8, track_x + tag_w, track_y - 8, stroke=CORAL, width=2))
    out.append(txt(track_x, track_y - 14, f'{esc(tg["what"].split("—")[0].strip())}  '
                   f'(residues {first}–{last})', size=11.5, fill=CORAL, weight=700))
    out.append(txt(track_x + track_w, track_y - 14,
                   f"the actual protein — {n_pos - last} residues that fold", size=11.5,
                   fill=DIM, anchor="end"))

    # the two numbers that make it a failure rather than a quirk
    out.append(txt(track_x, track_y + 48, "mutating the tag measures", size=11.5, fill=FAINT))
    out.append(txt(track_x, track_y + 70, num(tg["measured_ddg_in_tag"], "+.2f") + " kcal/mol",
                   size=20, fill=INK, weight=800))
    out.append(txt(track_x, track_y + 86, "nothing — it holds up no structure", size=11,
                   fill=FAINT))
    out.append(txt(track_x + 230, track_y + 48, "but ESM-2 scores it", size=11.5, fill=FAINT))
    out.append(txt(track_x + 230, track_y + 70, num(tg["esm2_in_tag"], "+.2f"), size=20,
                   fill=CORAL, weight=800))
    out.append(txt(track_x + 230, track_y + 86, "defending it as conserved", size=11,
                   fill=FAINT))
    out.append("</svg>")
    return "".join(out)


# ---------------------------------------------------------------------------------------------
# 8. The page shell
# ---------------------------------------------------------------------------------------------
STYLE = """
*{margin:0;padding:0;box-sizing:border-box}
html,body{background:#060a12;}
body{
  font-family:"Inter","Segoe UI",system-ui,-apple-system,"Helvetica Neue",Arial,sans-serif;
  -webkit-font-smoothing:antialiased;
  display:flex;align-items:center;justify-content:center;
  width:100vw;height:100vh;overflow:hidden;
}
/* The slide is laid out at exactly 1920x1080 and then scaled to whatever window it is
   opened in (the --s variable is set by the five lines of script at the end of the body),
   so it looks the same on a laptop, on a projector, and in Print -> Save as PDF. */
.slide{
  width:1920px;height:1080px;flex:none;
  transform:scale(var(--s,1));transform-origin:center center;
  padding:46px 54px 34px;
  display:flex;flex-direction:column;gap:20px;
  color:#eef3fb;
  background:
    radial-gradient(1100px 620px at 12% -8%,rgba(61,220,151,.13),transparent 60%),
    radial-gradient(1000px 640px at 92% 4%,rgba(106,166,255,.14),transparent 62%),
    linear-gradient(160deg,#0a1322 0%,#0d1829 48%,#0a111d 100%);
}
/* ---- header ---- */
.head{display:flex;align-items:flex-end;justify-content:space-between;gap:40px}
h1{font-size:52px;font-weight:800;letter-spacing:-.022em;line-height:1.04}
h1 .hl{color:#3ddc97}
.sub{margin-top:10px;font-size:21px;color:#93a4be;font-weight:400;letter-spacing:-.005em}
.prov{text-align:right;font-size:13px;line-height:1.75;color:#5d6f8c;white-space:nowrap}
.prov b{color:#93a4be;font-weight:600}
/* ---- the scale chips ---- */
.chips{display:flex;gap:12px}
.chip{
  flex:1;display:flex;align-items:baseline;gap:11px;
  padding:13px 20px;border-radius:12px;
  background:rgba(255,255,255,.035);border:1px solid rgba(255,255,255,.07);
}
.chip .n{font-size:27px;font-weight:800;letter-spacing:-.02em;color:#eef3fb}
.chip .n.green{color:#3ddc97}
.chip .l{font-size:13px;color:#93a4be;line-height:1.25}
/* ---- cards ---- */
.row{display:flex;gap:18px;flex:1;min-height:0}
.card{
  flex:1;min-width:0;display:flex;flex-direction:column;
  padding:20px 24px 16px;border-radius:16px;
  background:rgba(255,255,255,.035);border:1px solid rgba(255,255,255,.075);
}
.card h2{font-size:21px;font-weight:700;letter-spacing:-.012em;line-height:1.2}
.card .note{margin-top:3px;font-size:13px;color:#93a4be;line-height:1.35}
.num{
  display:inline-flex;align-items:center;justify-content:center;
  width:23px;height:23px;margin-right:9px;border-radius:7px;flex:none;
  background:rgba(106,166,255,.16);color:#6aa6ff;font-size:12px;font-weight:800;
}
.card .hd{display:flex;align-items:flex-start;flex:none}
/* The chart takes whatever vertical room the card's text leaves and scales into it
   (viewBox + the default preserveAspectRatio), so a heading that wraps to an extra line
   shrinks the chart instead of overflowing the slide. */
.chart{display:block;width:100%;flex:1 1 auto;min-height:0;margin-top:8px}
.foot{
  margin-top:auto;padding-top:11px;font-size:12.5px;color:#5d6f8c;
  border-top:1px solid rgba(255,255,255,.07);
}
.foot b{color:#93a4be;font-weight:600}
/* ---- bottom row ---- */
.row.bottom{flex:none;height:292px}
.card.fail{flex:1.32}
.flip{
  margin-top:10px;display:flex;align-items:center;gap:14px;
  font-size:15px;color:#93a4be;
}
.flip .was{color:#ff6b6b;font-weight:800;font-size:19px}
.flip .now{color:#3ddc97;font-weight:800;font-size:19px}
.flip .arrow{color:#5d6f8c;font-size:17px}
.card.verdict{
  flex:1;background:linear-gradient(150deg,rgba(61,220,151,.14),rgba(61,220,151,.04));
  border-color:rgba(61,220,151,.3);
}
.verdict .big{margin-top:14px;font-size:28px;font-weight:800;letter-spacing:-.018em;line-height:1.26}
.verdict .big .no{color:#ff6b6b}
.verdict .big .yes{color:#3ddc97}
.verdict ul{margin-top:14px;list-style:none;display:flex;flex-direction:column;gap:7px}
.verdict li{font-size:14.5px;color:#c3cfe2;line-height:1.4;padding-left:17px;position:relative}
.verdict li::before{content:"";position:absolute;left:0;top:7px;width:7px;height:7px;
  border-radius:2px;background:#3ddc97;opacity:.8}
.verdict li.no::before{background:#ff6b6b}
/* ---- Print -> Save as PDF: one 16:9 page, unscaled, with the dark ground kept ---- */
@media print{
  @page{size:1920px 1080px;margin:0}
  html,body{width:1920px;height:1080px;overflow:visible}
  body{display:block}
  .slide{transform:none}
  *{-webkit-print-color-adjust:exact;print-color-adjust:exact}
}
"""


def build_page(s: dict, rhos: list[float]) -> str:
    corr, clf, pos, tag = s["corr"], s["clf"], s["pos"], s["tag"]
    within = corr["within_domain"]
    mono = corr["monotonicity"]
    band = clf["bands"]["0.5"]
    best_auc = max(c["auc"] for c in band["per_class"].values())
    best_class = max(band["per_class"], key=lambda c: band["per_class"][c]["auc"])
    top50 = band["top_k"]["stabilizing"]["at_k"]["50"]
    mch = pos["2MCH"]["purification_tag"]
    n_tagged = sum(1 for hit in tag["sweep_hits"] if hit["called_tag"])

    head = f"""
<header class="head">
  <div>
    <h1>Does “looks natural” mean <span class="hl">“folds stably”</span>?</h1>
    <p class="sub">ESM-2 scores how natural a protein sequence looks. We asked it to rank
       {corr['pooled']['n']:,} single point mutations against their measured stability.</p>
  </div>
  <div class="prov">
    Ground truth <b>Tsuboyama et al. 2023</b>, proteolysis ΔΔG<br>
    Nature 620, 434–444 · ΔΔG &gt; 0 = more stable<br>
    protops · RUN-50 … RUN-85, RUN-90
  </div>
</header>"""

    chips = f"""
<div class="chips">
  <div class="chip"><span class="n">{corr['pooled']['n']:,}</span>
    <span class="l">single point mutations<br>one measured ΔΔG each</span></div>
  <div class="chip"><span class="n">{within['n_domains']}</span>
    <span class="l">natural protein domains<br>≤ 72 residues</span></div>
  <div class="chip"><span class="n">650M</span>
    <span class="l">ESM-2, masked marginals<br>sequence in, score out</span></div>
  <div class="chip"><span class="n green">0</span>
    <span class="l">structures used to score<br>no alignment, no MSA</span></div>
</div>"""

    card1 = f"""
<section class="card">
  <div class="hd"><span class="num">1</span><div>
    <h2>It ranks <i>within</i> a protein — never between them</h2>
    <p class="note">The pooled number everyone quotes is two questions averaged together.</p>
  </div></div>
  {panel_decomposition(corr, rhos)}
  <p class="foot"><b>{within['n_at_or_above_0.5']} of {within['n_domains']}</b> domains reach
     ρ +0.50; {within['n_below_zero']} is negative ({esc(within['worst_domain'])} — see ④).
     Removing the between-domain baseline three independent ways agrees:
     +{within['rho_pooled_centred']:.3f} centred, +{within['rho_pooled_ranknormalised']:.3f}
     rank-normalised.</p>
</section>"""

    card2 = f"""
<section class="card">
  <div class="hd"><span class="num">2</span><div>
    <h2>The ranking is informative along its whole length</h2>
    <p class="note">Mean measured ΔΔG per decile of the ESM-2 score, 95% band.</p>
  </div></div>
  {panel_deciles(corr)}
  <p class="foot"><b>{mono['n_steps_significant']} of 9</b> steps are statistically significant
     (flat at {esc(', '.join(mono['flat_steps']).replace('->', '→') or '—')}).
     But the top decile still averages {num(mono['ddg_last'], '.2f')} kcal/mol — the <i>enrichment</i> in ③,
     not this curve, is what makes the score useful.</p>
</section>"""

    card3 = f"""
<section class="card">
  <div class="hd"><span class="num">3</span><div>
    <h2>A weak classifier, but a strong filter</h2>
    <p class="note">Of the K mutations it likes most, how many are truly stabilizing
       (measured ΔΔG &gt; +0.5 kcal/mol)?</p>
  </div></div>
  {panel_topk(clf)}
  <p class="foot">As a classifier it is barely worth having — best ROC-AUC
     <b>{best_auc:.2f}</b> ({esc(best_class)}). As a shortlist it is worth a lot: AUC averages over
     the whole ranking, and a designer only ever reads its head.</p>
</section>"""

    card4 = f"""
<section class="card fail">
  <div class="hd"><span class="num">4</span><div>
    <h2>One named failure mode: it defends purification tags</h2>
    <p class="note">{esc(within['worst_domain'])}, the one domain where the score runs backwards,
       begins with laboratory sequence that was never part of the protein.</p>
  </div></div>
  {panel_failure(pos, tag, within["worst_domain"])}
  <div class="flip">Drop those residues and the domain flips:
    <span class="was">ρ {num(mch["rho_mutation_with_tag"])}</span>
    <span class="arrow">→</span>
    <span class="now">{num(mch["rho_mutation_without_tag"])}</span>
  </div>
  <p class="foot">Only <b>{n_tagged} of {tag['n_domains']}</b> domains carry one, so pooled ρ moves
     just {num(tag['delta_rho_singles'], '+.4f')} — a local artefact, not a correction. Strip tags before
     scoring anything.</p>
</section>"""

    card5 = f"""
<section class="card verdict">
  <div class="hd"><span class="num">5</span><div><h2>Verdict</h2></div></div>
  <p class="big"><span class="yes">A legitimate cheap filter.</span><br>
     <span class="no">Not a ΔΔG predictor.</span></p>
  <ul>
    <li>Shortlist mutations of <b>one</b> protein: ρ +{within['rho_median']:.2f} within a domain,
        {top50['enrichment']:.1f}× enrichment in its top 50.</li>
    <li class="no">Never compare proteins — that half of the signal is
        {num(within['rho_between_domains'])}.</li>
    <li class="no">Never read the score as kcal/mol.</li>
  </ul>
  <p class="foot">Zero-shot, sequence only — one T4 run per domain, ~52 s each
     (RUN-50 … RUN-85).</p>
</section>"""

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Can ESM-2 stand in for a measured ΔΔG?</title>
<style>{STYLE}</style></head>
<body><div class="slide">
{head}
{chips}
<div class="row">{card1}{card2}{card3}</div>
<div class="row bottom">{card4}{card5}</div>
</div>
<script>
// Fit the fixed 1920x1080 slide to the window, and to the page when printing.
const fit = () => document.documentElement.style.setProperty(
  '--s', Math.min(innerWidth / 1920, innerHeight / 1080));
addEventListener('resize', fit); fit();
</script>
</body></html>
"""


# ---------------------------------------------------------------------------------------------
# 9. Assemble
# ---------------------------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--step-dir", default=str(Path(__file__).resolve().parent))
    args = ap.parse_args()

    step = Path(args.step_dir)
    summaries = read_summaries(step / "data")
    rhos = per_domain_rho(step / "data" / "scored_mutations.csv")

    out = step / "plots" / "abstract_slide.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_page(summaries, rhos), encoding="utf-8")

    print(f"    wrote {out}  ({out.stat().st_size / 1024:.0f} KB, "
          f"{len(rhos)} domain ρ recomputed from the scored table)")
    print("    open it in a browser; Print → Save as PDF for a file to send")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
