"""Draw the structures of each RFdiffusion mode: the input, then each design, as C-alpha traces (one PNG per mode).

Example (called by test_modes.sh after the checks):
    pipenv run python examples/rfdiffusion/render_structures.py data/rfdiffusion/modes --input examples/alphafold2/1ubq.pdb
    # data/rfdiffusion/modes/unconditional/structures.png, .../partial_diffusion/structures.png, ...

What you see, per mode (the same colours as the checks in verify_mode.py):
- unconditional:      each design, blue (N-terminus) to red (C-terminus)
- partial_diffusion:  the input in grey; each design in red on top of it, superposed
- motif_scaffolding:  the input with the motif in red; each design with the re-found motif in red
- binder:             the target in grey and the hotspots in orange; each design adds the binder chain in blue
Needs numpy and matplotlib.
"""

import argparse
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from verify_mode import BINDER_LENGTH, HOTSPOTS, MOTIF, ca_array, read_chains, rmsd  # noqa: E402,F401

GREY, RED, BLUE, ORANGE = "#9ca3af", "#dc2626", "#2563eb", "#f97316"


def superpose(mobile: np.ndarray, ref: np.ndarray, rows: slice | None = None) -> np.ndarray:
    """`mobile` rotated and shifted onto `ref` (Kabsch). `rows` picks the points the fit uses; both are moved together."""
    rows = rows or slice(None)
    a, b = mobile[rows], ref[rows]
    u, _, vt = np.linalg.svd((a - a.mean(0)).T @ (b - b.mean(0)))
    rot = u @ np.diag([1, 1, np.sign(np.linalg.det(u @ vt))]) @ vt
    return (mobile - a.mean(0)) @ rot + b.mean(0)


def motif_start(motif: np.ndarray, chain: np.ndarray) -> int:
    """Where in `chain` the stretch that looks most like `motif` begins (the lowest-RMSD window)."""
    n = len(motif)
    return int(np.argmin([rmsd(motif, chain[i:i + n]) for i in range(len(chain) - n + 1)]))


def trace(ax, xyz: np.ndarray, colour, width: float = 2.2, alpha: float = 1.0) -> None:
    """A chain as a line through its C-alpha atoms; `colour` is one colour or a colormap's name."""
    if isinstance(colour, str) and colour in plt.colormaps:
        for i in range(len(xyz) - 1):
            ax.plot(*xyz[i:i + 2].T, color=plt.get_cmap(colour)(i / max(len(xyz) - 2, 1)), lw=width, alpha=alpha)
    else:
        ax.plot(*xyz.T, color=colour, lw=width, alpha=alpha)


def panel(ax, title: str, drawings: list) -> None:
    """One 3D panel: `drawings` = [(xyz, colour, width, alpha) | ("dots", xyz, colour)]."""
    points = []
    for d in drawings:
        if isinstance(d[0], str):
            ax.scatter(*d[1].T, color=d[2], s=60, depthshade=False, edgecolors="black", linewidths=0.6)
            points.append(d[1])
        else:
            trace(ax, *d)
            points.append(d[0])
    pts = np.vstack(points)
    mid, half = (pts.max(0) + pts.min(0)) / 2, (pts.max(0) - pts.min(0)).max() / 2
    ax.set_xlim(mid[0] - half, mid[0] + half), ax.set_ylim(mid[1] - half, mid[1] + half), ax.set_zlim(mid[2] - half, mid[2] + half)
    ax.set_box_aspect((1, 1, 1))
    ax.set_axis_off()
    ax.set_title(title, fontsize=10)


def draw_mode(mode: str, designs: list[Path], source: Path | None, out: Path) -> None:
    """Write `out` (a PNG): the input panel (if the mode has one) and one panel per design."""
    chains = [{c: ca_array(r) for c, r in read_chains(d).items()} for d in designs]
    src = {c: ca_array(r) for c, r in read_chains(source).items()} if source else None
    fig = plt.figure(figsize=(4.2 * (len(designs) + 1), 4.4))
    axes = [fig.add_subplot(1, len(designs) + 1, i + 1, projection="3d") for i in range(len(designs) + 1)]
    hot = np.array([read_chains(source)[c][k] for c, k in HOTSPOTS]) if mode == "binder" else None

    if mode == "unconditional":
        axes[0].text2D(0.5, 0.5, "input:\na 100-residue\nsequence\n(only its length\nis used)", ha="center", va="center", transform=axes[0].transAxes)
        axes[0].set_axis_off()
    elif mode == "partial_diffusion":
        panel(axes[0], f"input: ubiquitin, {len(src['A'])} residues", [(src["A"], GREY, 2.5, 1.0)])
    elif mode == "motif_scaffolding":
        chain, lo, hi = MOTIF
        residues = read_chains(source)[chain]
        keys = sorted(residues)
        i0, i1 = keys.index(lo), keys.index(hi) + 1
        panel(axes[0], f"input: ubiquitin, motif {chain}{lo}-{hi} in red", [(src[chain], GREY, 2.5, 1.0), (src[chain][i0:i1], RED, 4.5, 1.0)])
    elif mode == "binder":
        panel(axes[0], "input: target ubiquitin, hotspots in orange", [(src["A"], GREY, 2.5, 1.0), ("dots", hot, ORANGE)])

    for i, (d, ch) in enumerate(zip(designs, chains), 1):
        ax, name = axes[i], f"{d.stem}"
        if mode == "unconditional":
            panel(ax, f"{name}: {len(ch['A'])} residues", [(ch["A"], "turbo", 3.0, 1.0)])
        elif mode == "partial_diffusion":
            moved = superpose(ch["A"], src["A"])
            panel(ax, f"{name} (red) over the input (grey)", [(src["A"], GREY, 3.5, 0.8), (moved, RED, 2.0, 1.0)])
        elif mode == "motif_scaffolding":
            chain, lo, hi = MOTIF
            motif = np.array([v for k, v in sorted(read_chains(source)[chain].items()) if lo <= k <= hi])
            s = motif_start(motif, ch["A"])
            panel(ax, f"{name}: {len(ch['A'])} residues, motif in red", [(ch["A"], BLUE, 2.2, 0.9), (ch["A"][s:s + len(motif)], RED, 5.0, 1.0)])
        elif mode == "binder":
            names = sorted(ch)
            target, binder = ch[names[0]], ch[names[-1]]
            frame = superpose(np.vstack([target, binder]), np.vstack([src["A"], np.zeros((len(binder), 3))]), slice(0, len(target)))
            target, binder = frame[:len(target)], frame[len(target):]
            panel(ax, f"{name}: binder ({len(binder)} res) in blue", [(target, GREY, 2.5, 1.0), (binder, BLUE, 3.0, 1.0), ("dots", hot, ORANGE)])
    fig.suptitle(f"RFdiffusion, mode {mode}", fontsize=12)
    fig.tight_layout()
    fig.savefig(out, dpi=130)
    plt.close(fig)


def main(argv: list[str] | None = None) -> list[Path]:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("folder", type=Path, help="the folder of test_modes.sh: <mode>/STR-*.pdb below it")
    p.add_argument("--input", type=Path, help="the PDB given to the three structure modes")
    a = p.parse_args(argv)
    written = []
    for mode_dir in sorted(d for d in a.folder.iterdir() if d.is_dir()):
        designs = sorted(mode_dir.glob("STR-*.pdb"))
        if designs:
            out = mode_dir / "structures.png"
            draw_mode(mode_dir.name, designs, None if mode_dir.name == "unconditional" else a.input, out)
            print(out)
            written.append(out)
    return written


if __name__ == "__main__":
    main()
