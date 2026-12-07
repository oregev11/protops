"""render_structures.py and make_report.py: a picture per mode, and an HTML report with the pictures inside."""

import importlib.util
import json
import sys
from pathlib import Path

from .test_rfdiffusion_verify_mode import helix, write_pdb

ROOT = Path(__file__).resolve().parents[2] / "examples" / "rfdiffusion"
sys.path.insert(0, str(ROOT))


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_picture_is_drawn_for_every_mode_folder_and_the_html_embeds_it(tmp_path):
    mode = tmp_path / "unconditional"
    mode.mkdir()
    write_pdb(mode / "STR-1.pdb", {"A": (helix(100), 1)})

    [png] = load("render_structures").main([str(tmp_path)])
    results = tmp_path / "results.jsonl"
    results.write_text(json.dumps({"mode": "unconditional", "run": "RUN-1", "status": "ok", "seconds": 61, "params": "-",
                                   "passed": True, "checks": [[True, "fine"]]}) + "\n")
    report = load("make_report")
    markdown = report.report([json.loads(results.read_text())], tmp_path)
    page = report.to_html(markdown, tmp_path)

    assert png.exists() and "![unconditional" in markdown
    assert "data:image/png;base64," in page and "<table>" in page and "<li>✅ fine</li>" in page
