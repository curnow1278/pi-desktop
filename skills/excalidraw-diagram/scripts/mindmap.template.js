const fs = require('fs');
let seed = 2000;
const rnd = () => ++seed;
const now = Date.now();
const mkBase = (id, type, x, y, w, h, extra={}) => ({
  id, type, x, y, width: w, height: h, angle: 0,
  strokeColor: "#1e1e1e", backgroundColor: "transparent", fillStyle: "solid",
  strokeWidth: 2, strokeStyle: "solid", roughness: 1, opacity: 100,
  groupIds: [], frameId: null, roundness: null, seed: rnd(),
  version: 1, versionNonce: rnd(), isDeleted: false, boundElements: null,
  updated: now, link: null, locked: false, ...extra
});
const elements = [];
const addNode = (id, x, y, w, h, text, fs=20, bg="#dbe4ff") => {
  const rect = mkBase(id, "rectangle", x, y, w, h, {
    backgroundColor: bg, fillStyle: "solid", roundness: {type:3},
    boundElements: [{type:"text", id: id+"_t"}]
  });
  const lines = text.split("\n");
  const lh = fs*1.25;
  const textEl = mkBase(id+"_t", "text", x+10, y + h/2 - (lines.length*lh)/2, w-20, lines.length*lh, {
    text, fontSize: fs, fontFamily: 1, textAlign: "center", verticalAlign: "middle",
    containerId: id, originalText: text, lineHeight: 1.25,
    baseline: Math.round(fs*0.9), autoResize: true
  });
  elements.push(rect, textEl);
  return rect;
};
const addArrow = (id, x1, y1, x2, y2, strokeWidth=2) => {
  elements.push(mkBase(id, "arrow", x1, y1, Math.abs(x2-x1), Math.abs(y2-y1), {
    points: [[0,0],[x2-x1, y2-y1]], lastCommittedPoint: null,
    startBinding: null, endBinding: null, startArrowhead: null, endArrowhead: "arrow", strokeWidth
  }));
};
// Main nodes
const center = addNode("center", 580, 380, 300, 90, "Gilbert Strang's\nLinear Algebra", 24, "#dbe4ff");
const l1 = addNode("l1", 270, 140, 250, 70, "Vectors &\nMatrices", 20, "#e5dbff");
const l2 = addNode("l2", 270, 380, 250, 70, "Elimination\n& LU", 20, "#d3f9d8");
const l3 = addNode("l3", 270, 620, 250, 70, "Four\nSubspaces", 20, "#fff3bf");
const r1 = addNode("r1", 980, 140, 300, 70, "Orthogonality &\nLeast Squares", 20, "#ffe8cc");
const r2 = addNode("r2", 980, 380, 300, 70, "Determinants", 20, "#ffdeeb");
const r3 = addNode("r3", 980, 620, 300, 70, "Eigenvalues\n& SVD", 20, "#dbe4ff");
// Main arrows
addArrow("a_center_l1", 580, 425, 520, 175);
addArrow("a_center_l2", 580, 425, 520, 415);
addArrow("a_center_l3", 580, 425, 520, 655);
addArrow("a_center_r1", 880, 425, 980, 175);
addArrow("a_center_r2", 880, 425, 980, 415);
addArrow("a_center_r3", 880, 425, 980, 655);
// Children of Elimination & LU (left subtree)
const childTexts = [
  ["c1", "Row operations\n\u2192 upper triangular U", "#e7f5ff"],
  ["c2", "Multipliers l_ij\n(entry \u00f7 pivot)", "#e7f5ff"],
  ["c3", "A = LU\n(L lower, U upper)", "#e7f5ff"],
  ["c4", "With row swaps:\nPA = LU", "#e7f5ff"],
  ["c5", "Solve Ax = b:\nLy = b, then Ux = y", "#e7f5ff"]
];
let cy = 92;
for (const [id, label, bg] of childTexts) {
  const box = addNode(id, 20, cy, 200, 56, label, 15, bg);
  addArrow("a_"+id, 270, 415, 220, cy + 28, 1.5);
  cy += 94;
}
const scene = {
  type: "excalidraw", version: 2, source: "https://excalidraw.com",
  elements, appState: { gridSize: null, viewBackgroundColor: "#ffffff" }, files: {}
};
fs.writeFileSync("linear_algebra_mindmap.excalidraw", JSON.stringify(scene, null, 2));
console.log("wrote", elements.length, "elements");
