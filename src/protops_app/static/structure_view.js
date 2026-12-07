// Draws a structure in a 3Dmol viewer: cartoon for full backbones, a C-alpha trace for C-alpha-only files
// (Proteina designs have no N/C/O atoms, so a cartoon has nothing to follow). Detection is automatic.

/** True when every atom is a C-alpha: a backbone trace with no N/C/O atoms. `atoms` need `.atom` (PDB atom name). */
function isCaOnly(atoms) {
  return atoms.length > 0 && atoms.every((a) => a.atom === "CA");
}

const CHAIN_COLORS = [0x2563eb, 0xdc2626, 0x16a34a, 0xca8a04, 0x9333ea, 0x0891b2, 0xea580c, 0xdb2777];

/** Colour of residue i of n in chain number c: a rainbow along the chain ("spectrum"), or one colour per chain ("chain"). */
function traceColor(mode, chainIndex, i, n) {
  if (mode === "chain") return CHAIN_COLORS[chainIndex % CHAIN_COLORS.length];
  const hue = 240 * (1 - i / Math.max(n - 1, 1));   // blue (N-terminus) -> red (C-terminus), like the cartoon spectrum
  const channel = (k) => {                          // HSL(hue, 100%, 50%) -> one RGB channel, 0..255
    const x = (k + hue / 30) % 12;
    return Math.round(255 * (0.5 - 0.5 * Math.max(-1, Math.min(x - 3, 9 - x, 1))));
  };
  return (channel(0) << 16) | (channel(8) << 8) | channel(4);
}

/** Show the model already added to `viewer`. `color`: "spectrum" | "chain". */
function showStructure(viewer, color) {
  const atoms = viewer.getModel().selectedAtoms({});
  if (!isCaOnly(atoms)) {
    viewer.setStyle({}, { cartoon: color === "chain" ? { colorscheme: "chain" } : { color: "spectrum" } });
    return;
  }
  const chains = [...new Set(atoms.map((a) => a.chain))];
  chains.forEach((chain, c) => {
    const trace = atoms.filter((a) => a.chain === chain);
    trace.forEach((a, i) => {
      const hex = traceColor(color, c, i, trace.length);
      viewer.setStyle({ serial: a.serial }, { sphere: { radius: 0.45, color: hex } });
      if (i) {
        const p = trace[i - 1];
        viewer.addCylinder({ start: { x: p.x, y: p.y, z: p.z }, end: { x: a.x, y: a.y, z: a.z }, radius: 0.2, color: hex, fromCap: 1, toCap: 1 });
      }
    });
  });
}

if (typeof module !== "undefined") module.exports = { isCaOnly, traceColor };
