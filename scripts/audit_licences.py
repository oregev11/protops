#!/usr/bin/env python3
"""List the licence of every package locked in Pipfile.lock and flag the ones MIT redistribution cannot accept.

Usage:     pipenv run python scripts/audit_licences.py [--markdown] [--lock Pipfile.lock]
Arguments:
  --markdown   print the table as markdown (the body of the dependency table in docs/third-party-licences.md).
  --lock FILE  the lock file to read (default: Pipfile.lock at the repo root).
Reads the licence of each locked package from its installed metadata, so run it in the project environment
(`pipenv install --dev` first). Exit code: 0 when every package is permissive or listed in KNOWN, 1 otherwise.
Example:   pipenv run python scripts/audit_licences.py --markdown > /tmp/deps.md
"""

import argparse
import json
import re
import sys
from importlib import metadata
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# copyleft that would bind the combined work, and licences that forbid commercial or unrestricted use
BLOCKED = re.compile(r"\b(AGPL|GPL|SSPL|Non-?Commercial|CC[- ]BY[- ]NC|Commons Clause)", re.I)
# weak copyleft / file-level: fine to depend on and to redistribute unmodified, but worth a line in the table
WEAK = re.compile(r"\b(LGPL|MPL|Mozilla|EPL)", re.I)
# licence text that an installed package gives only as a long file or a vague word: verified by hand, with the reason
KNOWN = {}


def licence_of(dist: metadata.Distribution) -> str:
    meta = dist.metadata
    expression = (meta.get("License-Expression") or "").strip()
    if expression:
        return expression
    classifiers = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    classifiers = [c for c in classifiers if c != "OSI Approved"]
    text = (meta.get("License") or "").strip()
    if classifiers:
        return "; ".join(classifiers)
    return text.splitlines()[0][:60] if text else "UNKNOWN"


def locked_packages(lock: Path) -> dict[str, str]:
    data = json.loads(lock.read_text())
    return {name: section for section in ("default", "develop") for name in data.get(section, {})}


def rows(lock: Path) -> list[tuple[str, str, str, str]]:
    """(package, version, licence, group) for every locked package; group is runtime or dev."""
    out = []
    for name, section in sorted(locked_packages(lock).items()):
        try:
            dist = metadata.distribution(name)
            out.append((name, dist.version, KNOWN.get(name) or licence_of(dist), "runtime" if section == "default" else "dev"))
        except metadata.PackageNotFoundError:
            out.append((name, "?", "NOT INSTALLED (run pipenv install --dev)", "runtime" if section == "default" else "dev"))
    return out


def verdict(licence: str) -> str:
    if licence.startswith("NOT INSTALLED") or licence == "UNKNOWN":
        return "unknown"
    if BLOCKED.search(licence) and not re.search(r"\bLGPL", licence, re.I):
        return "blocked"
    return "weak copyleft" if WEAK.search(licence) or re.search(r"\bLGPL", licence, re.I) else "ok"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--markdown", action="store_true")
    parser.add_argument("--lock", type=Path, default=REPO / "Pipfile.lock")
    args = parser.parse_args()
    table = rows(args.lock)
    if args.markdown:
        print("| Package | Version | Licence | Used by |\n|---|---|---|---|")
        for name, version, licence, group in table:
            print(f"| {name} | {version} | {licence} | {group} |")
    bad = [(n, lic, verdict(lic)) for n, _, lic, _ in table if verdict(lic) in ("blocked", "unknown")]
    weak = [n for n, _, lic, _ in table if verdict(lic) == "weak copyleft"]
    print(f"{len(table)} packages; weak copyleft: {', '.join(weak) or 'none'}", file=sys.stderr)
    for name, licence, kind in bad:
        print(f"{kind.upper()}: {name}: {licence}", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
