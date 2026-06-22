/*
HIGH-RISK #4 (Chart/sidebar/vibe reorder persistence) — pure-fn unit test.

The reorder behavior (Issues 6 F3 / Issues 7 S3-S5 + S8) was previously covered
only by SOURCE-TEXT contracts (tests/test_ui_contracts.py::
test_i7_chart_vibe_order_config_contracts and test_e2_drag_reorder_persists)
that prove the drag/drop handler NAMES and endpoint wiring exist — not that the
underlying reorder MATH actually moves items correctly. The DOM drop handlers
can't run headless, but the two pure helpers they delegate to CAN:

  moveInArray(arr, fromId, toId)   — splice-based reorder used by sidebar/chart drops
  orderedByIds(items, ids, getId)  — applies a persisted id order, appending the rest

This extracts both, eval()s them, and asserts the math: items are preserved
(no drops/dupes), the dragged item relocates, missing/unknown ids are no-ops,
and degenerate inputs are handled purely.

Run:  node tests/test_ui_reorder.js
*/

const fs = require('fs');
const path = require('path');

const UI_PATH = path.join(__dirname, '..', 'prototypes', 'musicathon_mvp_ui.html');
const ui = fs.readFileSync(UI_PATH, 'utf8');

function extractFunction(src, name) {
  const re = new RegExp('function\\s+' + name + '\\s*\\([^)]*\\)\\s*\\{');
  const m = re.exec(src);
  if (!m) return '';
  const openBrace = m.index + m[0].length - 1;
  let depth = 0, i = openBrace;
  for (; i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}') { depth--; if (depth === 0) return src.slice(m.index, i + 1); }
  }
  return '';
}

const moveSrc = extractFunction(ui, 'moveInArray');
const ordSrc = extractFunction(ui, 'orderedByIds');
if (!moveSrc || !ordSrc) {
  console.error('FAIL: missing moveInArray/orderedByIds in prototype source');
  process.exit(1);
}
eval(moveSrc); // eslint-disable-line no-eval
eval(ordSrc);  // eslint-disable-line no-eval

let passed = 0, failed = 0;
function assert(name, cond, detail) {
  if (cond) { passed++; console.log('  PASS  ' + name); }
  else { failed++; console.log('  FAIL  ' + name + (detail ? ' — ' + detail : '')); }
}
function sameSet(a, b) {
  return a.length === b.length && a.every(x => b.includes(x)) && b.every(x => a.includes(x));
}

// ---------------------------------------------------------------------------
// moveInArray(arr, fromId, toId)
// ---------------------------------------------------------------------------
{
  const arr = ['A', 'B', 'C', 'D'];

  // (a) drag B onto D -> B relocates; every item still present exactly once.
  const a = arr.slice();
  moveInArray(a, 'B', 'D');
  assert('move B->D preserves all items (no drops/dupes)', sameSet(a, arr) && a.length === 4,
    a.join(','));
  assert('move B->D actually relocates B (B no longer at index 1 between A and C)',
    a[1] !== 'B', a.join(','));

  // (b) drag D onto B -> relocates the other direction; still all present.
  const b = arr.slice();
  moveInArray(b, 'D', 'B');
  assert('move D->B preserves all items', sameSet(b, arr) && b.length === 4, b.join(','));

  // (c) move to self is a no-op (same order returned).
  const c = arr.slice();
  moveInArray(c, 'A', 'A');
  assert('move A->A (self) is a no-op', c.join(',') === arr.join(','), c.join(','));

  // (d) unknown fromId is a no-op (defensive — shouldn't happen, must not throw).
  const d = arr.slice();
  moveInArray(d, 'Z', 'B');
  assert('move unknown fromId is a no-op', d.join(',') === arr.join(','), d.join(','));

  // (e) unknown toId is a no-op.
  const e = arr.slice();
  moveInArray(e, 'B', 'Z');
  assert('move unknown toId is a no-op', e.join(',') === arr.join(','), e.join(','));
}

// ---------------------------------------------------------------------------
// orderedByIds(items, ids, getId) — persisted order applied, rest appended.
// ---------------------------------------------------------------------------
{
  const items = [{ id: 'A' }, { id: 'B' }, { id: 'C' }, { id: 'D' }];
  const getId = it => it.id;

  // (a) ids [C,A] -> C,A first, then the unspecified (B,D) appended in original order.
  const out = orderedByIds(items, ['C', 'A'], getId);
  assert('orderedByIds prefixes the named ids in order',
    out[0].id === 'C' && out[1].id === 'A', out.map(x => x.id).join(','));
  assert('orderedByIds appends unspecified items after the named ones',
    sameSet(out.map(x => x.id), ['A', 'B', 'C', 'D']), out.map(x => x.id).join(','));
  assert('orderedByIds result length === items length', out.length === items.length);

  // (b) empty ids -> original order unchanged.
  const out2 = orderedByIds(items, [], getId);
  assert('orderedByIds empty ids -> original order', out2.map(x => x.id).join(',') === 'A,B,C,D');

  // (c) ids contains an unknown id -> ignored, no phantom entry.
  const out3 = orderedByIds(items, ['C', 'ZZZ', 'A'], getId);
  assert('orderedByIds ignores unknown ids (no phantom entries)', out3.length === 4 &&
    sameSet(out3.map(x => x.id), ['A', 'B', 'C', 'D']), out3.map(x => x.id).join(','));

  // (d) degenerate inputs do not throw.
  assert('orderedByIds handles null items', orderedByIds(null, ['A'], getId).length === 0);
  assert('orderedByIds handles null ids (falls back to item order)',
    orderedByIds(items.slice(), null, getId).map(x => x.id).join(',') === 'A,B,C,D');
}

console.log('\nResults: ' + passed + ' passed, ' + failed + ' failed, ' + (passed + failed) + ' total');
console.log('STATUS:', failed ? 'FAILURES' : 'ALL TESTS PASSED');
process.exit(failed ? 1 : 0);
