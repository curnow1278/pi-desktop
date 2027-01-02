---
name: excalidraw-diagram
description: >-
  Draw, clear, and edit diagrams (mind maps, flowcharts, concept maps) on excalidraw.com
  in the user's real Chrome via the Playwright CLI. Use when the user asks to draw on
  Excalidraw / a whiteboard canvas, or to build or edit a mind map.
disable-model-invocation: true
---

# Excalidraw diagrams via Playwright

Verified workflow for putting real, editable shapes on excalidraw.com fast.

## 1. Connect to real Chrome

Use the `playwright-real-chrome` skill. Set `PLAYWRIGHT_SKILL_DIR` to that
skill's directory (the bundled copy is a sibling of this skill). In Git Bash:

```bash
pw() { bash "$PLAYWRIGHT_SKILL_DIR/scripts/pw.sh" "$@"; }
```

- Open Chrome, then: `pw attach --cdp="extension://chrome/Default"`.
- If a connection approval appears, ask the user to approve it in Chrome.
- Verify with `pw -s=chrome tab-list`.

## 2. Open or reuse the canvas

```bash
pw -s=chrome tab-new https://excalidraw.com   # or tab-select the existing tab
```

- Make sure the Excalidraw tab is active/current before sending input.
- If the user asks to clear this canvas, use `pw -s=chrome press "Control+a"`
  then `pw -s=chrome press "Delete"`. Use a fresh canvas otherwise.

## 3. Draw by generating a .excalidraw file (do NOT hand-draw with the mouse)

Excalidraw has no `window.Excalidraw` API on excalidraw.com. Fastest reliable route:

1. A Node script builds a scene JSON file `name.excalidraw` (see
   `scripts/mindmap.template.js` for a complete, valid generator).
2. Drop it on the page — Excalidraw loads it and replaces the scene:

```bash
pw -s=chrome drop e5 --path="$PWD/name.excalidraw"
```

`e5` is the main app region ref from `snapshot` (works for a drop anywhere in the app;
re-run snapshot if refs changed). The page shows "Content replaced. Ctrl+Z to undo".

3. Screenshot and visually verify:

```bash
pw -s=chrome screenshot --filename=out.png
```

Then read `out.png` with the read tool. The viewport is ~1440x904 CSS px — keep
diagram coordinates inside that box or nodes go off-screen.

### Scene JSON gotchas (learned)

- Top level: `{type:"excalidraw", version:2, source:"https://excalidraw.com", elements:[...], appState:{gridSize:null, viewBackgroundColor:"#ffffff"}, files:{}}`
- Every element needs at least: `id, type, x, y, width, height, angle:0, strokeColor,
  backgroundColor, fillStyle, strokeWidth, strokeStyle, roughness, opacity, seed,
  version, versionNonce, isDeleted:false, boundElements, updated, link:null, locked:false`.
  Extra defaults: `groupIds:[], frameId:null, roundness:null`.
- Rounded nodes: `type:"rectangle"`, `roundness:{type:3}`, pastel `backgroundColor`.
- Node label: separate `type:"text"` element with `containerId` = rect id, and the rect
  gets `boundElements:[{type:"text", id: textId}]`. Position the text at
  `x+10, y + h/2 - (lines*fontSize*1.25)/2`; width `w-20`; `textAlign:"center"`,
  `verticalAlign:"middle"`, `fontFamily:1`, `originalText`, `lineHeight:1.25`,
  `baseline: Math.round(fontSize*0.9)`, `autoResize:true`. Manually wrap with `\n`.
- Connectors: `type:"arrow"` with `points:[[0,0],[dx,dy]]`, `x,y` at start,
  `startBinding:null, endBinding:null, startArrowhead:null, endArrowhead:"arrow"`.
  Arrows need not be bound; compute start/end at box edges.
- Avoid fancy glyphs the hand font may not render (e.g. subscripts like ℓᵢⱼ);
  plain `l_ij`, `->`, `A = LU` are safe. Keep labels short so they fit the box.
- Iterate by editing the generator and re-dropping the file (replaces the whole scene).
- Present the result, and when asked to "elaborate", add sub-branch boxes + arrows around
  the target node and re-drop.

## Examples

- `scripts/mindmap.template.js` — working generator used for a Gilbert Strang Linear
  Algebra mind map with a center node, 6 branches, and 5 detail sub-nodes.
