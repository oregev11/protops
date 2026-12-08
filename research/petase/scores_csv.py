"""Join every score of the PETase example into ONE CSV: a row per unique sequence.

Inputs are the CSVs `protops run result RUN-n --format csv` writes (any number, any model; a sequence scored by
several models gets all its scores on one row) and controls.fasta, which names the controls.
Output columns: name, group, sequence, esm2_ll, esm2_perplexity, esm_if_ll, esm_if_perplexity, n_subs, substitutions.

Usage:
    python3 -I research/petase/scores_csv.py --controls-fasta data/petase/controls.fasta \\
        --out data/petase/scores.csv designs_esm2.csv controls_esm2.csv designs_esm_if.csv controls_esm_if.csv
Example output (first lines):
    data/petase/scores.csv: 75 unique sequences
"""

import argparse
import csv
import re

FIRST_RESIDUE = 30  # 5XJH numbers its chain A from 30; the papers use the same numbers
SCORES = ["esm2_ll", "esm2_perplexity", "esm_if_ll", "esm_if_perplexity"]
STABILIZED = {"ThermoPETase", "DuraPETase", "FAST-PETase"}


def read_fasta(path: str) -> dict[str, str]:
    """{name: sequence}, the name being the header's first word."""
    records, name = {}, None
    for line in open(path):
        line = line.strip()
        if line.startswith(">"):
            name = line[1:].split()[0]
            records[name] = ""
        elif name:
            records[name] += line
    return records


def group(name: str | None) -> str:
    if name is None:
        return "design"
    if name == "wild_type":
        return "wild type"
    if name in STABILIZED:
        return "stabilized"
    return "destabilizing single" if re.fullmatch(r"[A-Z]\d+[A-Z]", name) else "less-stable variant"


def mutations(wild_type: str, sequence: str) -> list[str]:
    return [f"{a}{i + FIRST_RESIDUE}{b}" for i, (a, b) in enumerate(zip(wild_type, sequence)) if a != b]


def export(path: str, fasta_path: str, score_csvs: list[str]) -> None:
    """One row per unique sequence with every score the CSVs hold, its control name and group, and its substitutions."""
    sequences = read_fasta(fasta_path)
    names = {sequence: name for name, sequence in sequences.items()}
    rows = {}
    for csv_path in score_csvs:
        for row in csv.DictReader(open(csv_path)):
            rows.setdefault(row["sequence"], {}).update({k: row[k] for k in SCORES if row.get(k)})
    with open(path, "w", newline="") as out:
        writer = csv.DictWriter(out, ["name", "group", "sequence", *SCORES, "n_subs", "substitutions"])
        writer.writeheader()
        for sequence, scores in rows.items():
            subs = mutations(sequences["wild_type"], sequence)
            writer.writerow({"name": names.get(sequence, ""), "group": group(names.get(sequence)), "sequence": sequence,
                             **scores, "n_subs": len(subs), "substitutions": " ".join(subs)})
    print(f"{path}: {len(rows)} unique sequences")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--controls-fasta", required=True, help="names the controls; its wild_type is the reference")
    parser.add_argument("--out", required=True, help="the CSV to write")
    parser.add_argument("scores", nargs="+", help="result CSVs of the scoring runs")
    args = parser.parse_args()
    export(args.out, args.controls_fasta, args.scores)


if __name__ == "__main__":
    main()
