#!/usr/bin/env bash
# Download the PyRosetta wheel (1.67 GB) into a folder, resumable: re-run it after any interruption.
# The mirror is slow (about 1 MB/s) and drops long connections, so a plain `pip install` inside `docker build` can fail.
# Rosetta / PyRosetta is free only for academic and non-profit use; commercial users need a Rosetta license.
#
#   usage: models/rosetta_relax/fetch_wheel.sh [DIR]      (default .wheel)
set -euo pipefail

dir="${1:-.wheel}"
file="pyrosetta-2026.39+release.49e05e797c-cp311-cp311-linux_x86_64.whl"
size=1667921827
# sha256 of the wheel as downloaded and used for the builds (trust on first use: RosettaCommons publishes no checksum we know of).
# A truncated-then-padded or swapped file has the right size but not this hash.
sha256=d3ad3659c18201d15362095ac83eccca221bd06ea1c2024b65fee2384f56a3de
url="https://west.rosettacommons.org/pyrosetta/release/release/PyRosetta4.Release.python311.ubuntu.cxx11thread.serialization.wheel/$file"

mkdir -p "$dir"
for try in $(seq 1 200); do
  have=$(stat -c %s "$dir/$file" 2>/dev/null || echo 0)
  if [ "$have" = "$size" ]; then
    echo "$sha256  $dir/$file" | sha256sum -c --status - \
      || { echo "[fetch_wheel] checksum mismatch: delete $dir/$file and run again" >&2; exit 1; }
    echo "[fetch_wheel] done, checksum ok: $dir/$file"; exit 0
  fi
  echo "[fetch_wheel] try $try: $((have / 1048576)) / $((size / 1048576)) MB"
  curl -sS -L -C - --connect-timeout 30 --max-time 900 -o "$dir/$file" "$url" || sleep 5
done
echo "[fetch_wheel] gave up after 200 tries" >&2
exit 1
