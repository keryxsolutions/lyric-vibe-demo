/*
D1 (Pass 6 §Centralized dropdown positioning) — pure-fn unit test for
computeMenuPos(anchorRect, viewport, menuSize, opts).

There is no JS test runtime in this repo (AGENTS.md). The repo convention for
verifying prototype JS without a browser is literal source-text contracts
(tests/test_ui_contracts.py). For the position *math* we go one layer further:
this file reads prototypes/musicathon_mvp_ui.html, extracts the EXACT source of
`computeMenuPos` via brace-counting, and eval()s it — so the node test exercises
the single source of truth (the prototype), not a duplicated copy. If the
prototype's math drifts, this test fails; if the test drifts, it fails too.

computeMenuPos is DOM-free by contract (placeMenu is the DOM wrapper), so it
runs cleanly under node with no window/document.

Run:  node tests/test_ui_place_menu.js
*/

const fs = require('fs');
const path = require('path');

const UI_PATH = path.join(__dirname, '..', 'prototypes', 'musicathon_mvp_ui.html');
const ui = fs.readFileSync(UI_PATH, 'utf8');

function extractFunction(src, name) {
  const re = new RegExp('function\\s+' + name + '\\s*\\([^)]*\\)\\s*\\{');
  const m = re.exec(src);
  if (!m) return '';
  // Slice from the `function` keyword (m.index) through the balanced closing
  // brace, so eval() sees a real FunctionDeclaration, not a bare block.
  const openBrace = m.index + m[0].length - 1;
  let depth = 0, i = openBrace;
  for (; i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}') { depth--; if (depth === 0) return src.slice(m.index, i + 1); }
  }
  return '';
}

const fnSrc = extractFunction(ui, 'computeMenuPos');
if (!fnSrc) {
  console.error('FAIL: computeMenuPos not found in prototype source');
  process.exit(1);
}

// Eval the single source of truth into this scope (no DOM needed).
eval(fnSrc); // eslint-disable-line no-eval

let passed = 0, failed = 0;
function assert(name, cond, detail) {
  if (cond) { passed++; console.log('  PASS  ' + name); }
  else { failed++; console.log('  FAIL  ' + name + (detail ? ' — ' + detail : '')); }
}

const VW = 1200, VH = 600, MARGIN = 6;
const vp = { width: VW, height: VH };

// 1) Flip UP: anchor near the bottom → menu opens ABOVE the anchor.
{
  const pos = computeMenuPos({ top: 580, bottom: 595, left: 100, right: 200 }, vp, { width: 200, height: 300 });
  assert('flip up: top sits above the anchor (top < anchor.top)', pos.top < 580, 'top=' + pos.top);
  assert('flip up: menu stays on-screen (top >= margin)', pos.top >= MARGIN, 'top=' + pos.top);
}

// 2) Clamp DOWN (vertical clamp): menu taller than the viewport → pinned to top margin,
//    never overflowing past the bottom edge off-screen negatively.
{
  const pos = computeMenuPos({ top: 580, bottom: 595, left: 100, right: 200 }, vp, { width: 200, height: 700 });
  assert('clamp down: taller-than-viewport menu pins to top margin', pos.top === MARGIN, 'top=' + pos.top);
}

// 3) Clamp LEFT: anchor near the right edge → left clamped so the menu fits.
{
  const pos = computeMenuPos({ top: 100, bottom: 120, left: 1150, right: 1200 }, vp, { width: 200, height: 200 });
  assert('clamp left: menu right edge <= viewport - margin', pos.left + 200 <= VW - MARGIN, 'left=' + pos.left);
  assert('clamp left: left moved left of the anchor', pos.left < 1150, 'left=' + pos.left);
}

// 4) Clamp RIGHT / near LEFT edge: anchor straddling the left edge → left >= margin.
{
  const pos = computeMenuPos({ top: 100, bottom: 120, left: -10, right: 90 }, vp, { width: 200, height: 200 });
  assert('clamp right: left clamped to >= margin', pos.left >= MARGIN, 'left=' + pos.left);
}

// 5) Default: mid-screen anchor with room below → opens directly below, left tracks anchor.
{
  const pos = computeMenuPos({ top: 100, bottom: 120, left: 100, right: 200 }, vp, { width: 200, height: 200 });
  assert('default: opens below anchor (top == bottom + margin)', pos.top === 120 + MARGIN, 'top=' + pos.top);
  assert('default: left tracks anchor left', pos.left === 100, 'left=' + pos.left);
}

console.log('\nResults: ' + passed + ' passed, ' + failed + ' failed, ' + (passed + failed) + ' total');
console.log('STATUS:', failed ? 'FAILURES' : 'ALL TESTS PASSED');
process.exit(failed ? 1 : 0);
