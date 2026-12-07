"""Turn the per-mode results of test_modes.sh into a markdown report.

Example:
    python3 examples/rfdiffusion/make_report.py data/rfdiffusion/modes/results.jsonl > data/rfdiffusion/modes/report.md
    python3 examples/rfdiffusion/make_report.py data/rfdiffusion/modes/results.jsonl --html data/rfdiffusion/modes/report.html

The markdown links each mode's `<mode>/structures.png` (render_structures.py); the HTML embeds the pictures, so it is one
file you can attach or mail. Pictures are skipped for a mode whose PNG does not exist.
"""

import argparse
import base64
import html
import json
import re
from datetime import date
from pathlib import Path

WHAT = {
    "unconditional": "a brand-new backbone of the length of the input sequence (100)",
    "partial_diffusion": "variants of the input backbone (noised, then denoised)",
    "motif_scaffolding": "a scaffold that keeps ubiquitin's helix A23-34 in place",
    "binder": "a new 40-60 residue chain that binds ubiquitin near hotspots A8, A44, A68",
}


def report(results: list[dict], folder: Path | None = None) -> str:
    lines = [f"# RFdiffusion, all four modes on the cloud hub (T4), {date.today()}", "",
             "| mode | run | status | time | result |", "|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| `{r['mode']}` | {r['run']} | {r['status']} | {r['seconds'] // 60} min {r['seconds'] % 60:02d} s | "
                     f"**{'PASS' if r['passed'] else 'FAIL'}** |")
    for r in results:
        lines += ["", f"## `{r['mode']}`: {WHAT[r['mode']]}", "", f"Run {r['run']} (`{r['status']}`), params: `{r['params']}`", ""]
        if folder and (folder / r["mode"] / "structures.png").exists():
            lines += [f"![{r['mode']}: the input and each design]({r['mode']}/structures.png)", ""]
        lines += [f"- {'✅' if ok else '❌'} {msg}" for ok, msg in r["checks"]]
    return "\n".join(lines) + "\n"


def to_html(markdown: str, folder: Path) -> str:
    """The report as one self-contained HTML page (the pictures are embedded): just the few markdown forms report() writes."""
    def inline(text: str) -> str:
        text = html.escape(text)
        return re.sub(r"`([^`]*)`", r"<code>\1</code>", re.sub(r"\*\*([^*]*)\*\*", r"<b>\1</b>", text))

    body, rows, items = [], [], []
    for line in markdown.splitlines() + [""]:
        if line.startswith("|"):
            if not set(line) <= set("|- "):
                rows.append([inline(c.strip()) for c in line.strip("|").split("|")])
            continue
        if rows:
            head, *rest = rows
            body.append("<table><tr>" + "".join(f"<th>{c}</th>" for c in head) + "</tr>"
                        + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rest) + "</table>")
            rows = []
        if line.startswith("- "):
            items.append(f"<li>{inline(line[2:])}</li>")
            continue
        if items:
            body.append("<ul>" + "".join(items) + "</ul>")
            items = []
        if m := re.match(r"!\[(.*)\]\((.*)\)", line):
            data = base64.b64encode((folder / m.group(2)).read_bytes()).decode()
            body.append(f'<img alt="{html.escape(m.group(1))}" src="data:image/png;base64,{data}">')
        elif line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            body.append(f"<h{level}>{inline(line.lstrip('# '))}</h{level}>")
        elif line:
            body.append(f"<p>{inline(line)}</p>")
    return ("<!doctype html><meta charset=utf-8><title>RFdiffusion modes</title><style>body{font:15px system-ui;max-width:1100px;margin:2em auto;"
            "padding:0 1em}img{max-width:100%}table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:4px 10px}"
            "code{background:#f3f4f6;padding:1px 4px}</style>" + "\n".join(body))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("results", type=Path, help="results.jsonl written by test_modes.sh")
    parser.add_argument("--html", type=Path, help="also write the report here as one HTML file with the pictures inside")
    args = parser.parse_args()
    text = report([json.loads(line) for line in args.results.read_text().splitlines() if line.strip()], args.results.parent)
    print(text, end="")
    if args.html:
        args.html.write_text(to_html(text, args.results.parent))
