/*
Issues 8 Milestone A (column resize, #2/#4/#6) — pure-fn unit test.

The resize behavior was previously covered only by SOURCE-TEXT contracts
(tests/test_ui_contracts.py::test_i7_column_resize_width_persistence) that prove
the handler NAMES and endpoint wiring exist — not that the width MATH is correct,
and critically not that a column can shrink BELOW its content width down to
minWidth (the #2 core). The DOM pointer handlers can't run headless, but the five
pure helpers they delegate to CAN:

  nextColumnWidth(initialWidth, deltaX, minWidth, maxWidth)
      -> clamp(initial + delta, min, max); the #2 fix lives here (content width
         is irrelevant — only the declared width + delta + clamps decide).
  applyColumnWidth(widths, colId, width)
      -> mutate-and-return widths map; finite >=0 rounded in, bad input no-op.
  autoFitColumnWidth(samples, headerLabel, minWidth, maxWidth)
      -> clamp(max(widest sample, header estimate) + padding, min, max) (#4).
  clampInitialWidth(measured, cap, minWidth)
      -> first-load content width clamp (measured width capped at 400 in UI).
  enqueueDragPersistence(queue, op)
      -> coalesce by key, latest payload wins, insertion order preserved (#5).

This extracts each, eval()s it, and asserts the math from the loop doc Phase 4
(#3/#4/#5/#6). It mirrors the extractFunction + eval pattern in
tests/test_ui_reorder.js.

Run:  node tests/test_ui_column_resize.js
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

// Each pure fn is eval'd from the prototype source; all are self-contained.
const FNS = ['nextColumnWidth', 'applyColumnWidth', 'autoFitColumnWidth', 'clampInitialWidth', 'enqueueDragPersistence'];
const src = {};
for (const name of FNS) {
  src[name] = extractFunction(ui, name);
  if (!src[name]) {
    console.error('FAIL: missing ' + name + ' in prototype source');
    process.exit(1);
  }
  // eslint-disable-next-line no-eval
  eval(src[name]);
}

let passed = 0, failed = 0;
function assert(name, cond, detail) {
  if (cond) { passed++; console.log('  PASS  ' + name); }
  else { failed++; console.log('  FAIL  ' + name + (detail ? ' — ' + detail : '')); }
}
function eq(actual, expected) { return actual === expected; }
function deepEq(a, b) { return JSON.stringify(a) === JSON.stringify(b); }

// ---------------------------------------------------------------------------
// nextColumnWidth(initialWidth, deltaX, minWidth, maxWidth)
// ---------------------------------------------------------------------------
{
  // normal grow / shrink
  assert('grow +50', eq(nextColumnWidth(100, 50, 20, 800), 150));
  assert('shrink -50', eq(nextColumnWidth(200, -50, 20, 800), 150));

  // THE #2 CORE: shrinking below an arbitrary "content width" is allowed down to
  // minWidth. The pure fn knows nothing about content width — only declared width
  // + delta + clamps. A column whose content is 400px, dragged left past its min,
  // collapses to min (ellipsis then clips the rest).
  assert('#2 core: shrink below content (400px) down to min 20',
    eq(nextColumnWidth(400, -500, 20, 800), 20), String(nextColumnWidth(400, -500, 20, 800)));
  assert('huge negative delta floors at min', eq(nextColumnWidth(100, -100000, 20, 800), 20));

  // clamp at max
  assert('grow past max clamps to max', eq(nextColumnWidth(100, 10000, 20, 800), 800));

  // deltaX === 0 -> initialWidth (no-op)
  assert('deltaX 0 returns initialWidth', eq(nextColumnWidth(123, 0, 20, 800), 123));
  assert('deltaX 0 still clamps a sub-min initial to min', eq(nextColumnWidth(5, 0, 20, 800), 20));

  // integer rounding
  assert('rounds to integer', eq(nextColumnWidth(100, 1.6, 20, 800), 102), String(nextColumnWidth(100, 1.6, 20, 800)));

  // maxWidth omitted / Infinity -> no upper clamp
  assert('maxWidth omitted (undefined) -> no upper clamp', eq(nextColumnWidth(100, 1000, 20), 1100), String(nextColumnWidth(100, 1000, 20)));
  assert('maxWidth Infinity -> no upper clamp', eq(nextColumnWidth(100, 50, 20, Infinity), 150));

  // non-finite inputs coerced (init NaN -> 0; dx NaN -> 0)
  assert('initialWidth NaN coerces to 0', eq(nextColumnWidth(NaN, 50, 20, 800), 50), String(nextColumnWidth(NaN, 50, 20, 800)));
  assert('deltaX NaN coerces to 0 (returns initial)', eq(nextColumnWidth(100, NaN, 20, 800), 100));

  // negative minWidth treated as 0
  assert('negative minWidth treated as 0', eq(nextColumnWidth(100, -200, -10, 800), 0), String(nextColumnWidth(100, -200, -10, 800)));
}

// ---------------------------------------------------------------------------
// applyColumnWidth(widths, colId, width)  — mutate-and-return
// ---------------------------------------------------------------------------
{
  // sets a new key
  assert('sets new key', deepEq(applyColumnWidth({}, 'title', 200), { title: 200 }));

  // overwrites an existing key
  assert('overwrites existing key', deepEq(applyColumnWidth({ title: 100 }, 'title', 200), { title: 200 }));

  // ignores NaN / Infinity / negative (no-op — value left untouched, key not created)
  assert('NaN is a no-op (existing preserved)', deepEq(applyColumnWidth({ title: 100 }, 'title', NaN), { title: 100 }));
  assert('Infinity is a no-op', deepEq(applyColumnWidth({ title: 100 }, 'title', Infinity), { title: 100 }));
  assert('negative is a no-op', deepEq(applyColumnWidth({ title: 100 }, 'title', -5), { title: 100 }));
  assert('NaN is a no-op (key not created)', deepEq(applyColumnWidth({}, 'title', NaN), {}));

  // rounds a valid finite value
  assert('rounds valid value', deepEq(applyColumnWidth({}, 'title', 199.7), { title: 200 }));

  // unrelated keys preserved
  assert('unrelated keys preserved', deepEq(applyColumnWidth({ artist: 160 }, 'title', 200), { artist: 160, title: 200 }));

  // returns the (mutated) map reference
  const m = { x: 1 };
  assert('returns the same map reference', applyColumnWidth(m, 'y', 9) === m);

  // degenerate inputs do not throw
  assert('null widths -> no throw, returns null', applyColumnWidth(null, 't', 5) === null);
  assert('null colId -> no-op no throw', deepEq(applyColumnWidth({ title: 1 }, null, 5), { title: 1 }));
}

// ---------------------------------------------------------------------------
// autoFitColumnWidth(samples, headerLabel, minWidth, maxWidth)  — #4
// (header estimate = label.length * 7; padding = 24)
// ---------------------------------------------------------------------------
{
  // picks the widest sample
  assert('widest sample wins', eq(autoFitColumnWidth([50, 200, 120], 'X', 30, 800), 224),
    String(autoFitColumnWidth([50, 200, 120], 'X', 30, 800))); // max(200,7)+24

  // header wins when wider than all samples (31 chars * 7 = 217)
  assert('header wins over narrow samples', eq(autoFitColumnWidth([10, 20], 'A Very Long Column Header Label', 30, 800), 241),
    String(autoFitColumnWidth([10, 20], 'A Very Long Column Header Label', 30, 800))); // max(20,217)+24

  // empty samples -> header/min
  assert('empty samples -> header+padding', eq(autoFitColumnWidth([], 'Abc', 30, 800), 45),
    String(autoFitColumnWidth([], 'Abc', 30, 800))); // max(0,21)+24
  assert('empty samples + empty header -> min', eq(autoFitColumnWidth([], '', 30, 800), 30),
    String(autoFitColumnWidth([], '', 30, 800)));

  // clamps to max
  assert('clamps to max', eq(autoFitColumnWidth([2000], 'X', 30, 800), 800),
    String(autoFitColumnWidth([2000], 'X', 30, 800)));

  // respects min
  assert('respects min', eq(autoFitColumnWidth([], '', 60, 800), 60),
    String(autoFitColumnWidth([], '', 60, 800)));

  // padding added exactly once (not per sample)
  assert('padding added once', eq(autoFitColumnWidth([100], 'X', 30, 800), 124),
    String(autoFitColumnWidth([100], 'X', 30, 800))); // 100+24, not 100+24+...

  // non-finite samples ignored (NaN/Infinity/non-numeric -> treated as 0/absent)
  assert('non-finite samples ignored', eq(autoFitColumnWidth([NaN, 100, Infinity, 'abc'], 'X', 30, 800), 124),
    String(autoFitColumnWidth([NaN, 100, Infinity, 'abc'], 'X', 30, 800)));

  // maxWidth omitted -> no upper clamp
  assert('maxWidth omitted -> no upper clamp', eq(autoFitColumnWidth([2000], 'X', 30), 2024),
    String(autoFitColumnWidth([2000], 'X', 30)));
}

// ---------------------------------------------------------------------------
// clampInitialWidth(measured, cap, minWidth) — initial-fit cap/min clamp
// ---------------------------------------------------------------------------
{
  assert('initial clamp passes measured below cap', eq(clampInitialWidth(240, 400, 20), 240), String(clampInitialWidth(240, 400, 20)));
  assert('initial clamp caps wide content at 400', eq(clampInitialWidth(900, 400, 20), 400), String(clampInitialWidth(900, 400, 20)));
  assert('initial clamp floors tiny content at min', eq(clampInitialWidth(5, 400, 20), 20), String(clampInitialWidth(5, 400, 20)));
  assert('initial clamp rounds fractional measured width', eq(clampInitialWidth(123.6, 400, 20), 124), String(clampInitialWidth(123.6, 400, 20)));
  assert('initial clamp omitted/invalid cap -> no upper clamp', eq(clampInitialWidth(900, undefined, 20), 900), String(clampInitialWidth(900, undefined, 20)));
  assert('initial clamp non-finite measured -> min', eq(clampInitialWidth(NaN, 400, 20), 20), String(clampInitialWidth(NaN, 400, 20)));
}

// ---------------------------------------------------------------------------
// enqueueDragPersistence(queue, op)  — coalesce by key, latest wins, order kept
// ---------------------------------------------------------------------------
{
  const E = '/api/columns';

  // same key coalesces (length stays 1, latest payload wins)
  let q = [];
  q = enqueueDragPersistence(q, { endpoint: E, profile: 'p1', payload: { w: 1 } });
  q = enqueueDragPersistence(q, { endpoint: E, profile: 'p1', payload: { w: 2 } });
  assert('same key coalesces to length 1', q.length === 1, 'len=' + q.length);
  assert('latest payload wins on coalesce', q[0].payload.w === 2, JSON.stringify(q));

  // distinct keys both retained
  q = [];
  q = enqueueDragPersistence(q, { endpoint: E, profile: 'p1', payload: { w: 1 } });
  q = enqueueDragPersistence(q, { endpoint: E, profile: 'p2', payload: { w: 2 } });
  assert('distinct keys both retained', q.length === 2, 'len=' + q.length);

  // order stable: p1, p2, then p1 again -> [p1(updated), p2], length 2
  q = [];
  q = enqueueDragPersistence(q, { endpoint: E, profile: 'p1', payload: { w: 1 } });
  q = enqueueDragPersistence(q, { endpoint: E, profile: 'p2', payload: { w: 2 } });
  q = enqueueDragPersistence(q, { endpoint: E, profile: 'p1', payload: { w: 9 } });
  assert('order stable across re-enqueue (length 2)', q.length === 2, 'len=' + q.length);
  assert('order stable: p1 still first', q[0].profile === 'p1', q.map(o => o.profile).join(','));
  assert('order stable: p2 still second', q[1].profile === 'p2', q.map(o => o.profile).join(','));
  assert('order stable: p1 payload updated to latest', q[0].payload.w === 9, JSON.stringify(q[0]));

  // empty queue + op -> length 1
  assert('empty queue + op -> length 1', enqueueDragPersistence([], { endpoint: E, profile: 'p1', payload: {} }).length === 1);

  // does not drop unrelated ops
  q = [];
  ['p1', 'p2', 'p3'].forEach(p => { q = enqueueDragPersistence(q, { endpoint: E, profile: p, payload: {} }); });
  q = enqueueDragPersistence(q, { endpoint: E, profile: 'p1', payload: { w: 7 } });
  assert('unrelated ops not dropped (3 distinct profiles)', q.length === 3, 'len=' + q.length);
  assert('all three profiles present', ['p1', 'p2', 'p3'].every(p => q.some(o => o.profile === p)));

  // idempotent re-enqueue (same op twice -> length 1)
  q = [];
  q = enqueueDragPersistence(q, { endpoint: E, profile: 'p1', payload: { w: 1 } });
  q = enqueueDragPersistence(q, { endpoint: E, profile: 'p1', payload: { w: 1 } });
  assert('idempotent re-enqueue (length 1)', q.length === 1, 'len=' + q.length);

  // kind-based keying (sidebar/chart endpoints key by kind, not profile)
  assert('distinct kinds -> distinct keys',
    enqueueDragPersistence(
      enqueueDragPersistence([], { endpoint: '/api/x', kind: 'vibes', payload: {} }),
      { endpoint: '/api/x', kind: 'charts', payload: {} }).length === 2);

  // explicit op.key overrides endpoint/profile derivation
  q = [];
  q = enqueueDragPersistence(q, { key: 'k1', payload: { w: 1 } });
  q = enqueueDragPersistence(q, { key: 'k1', payload: { w: 2 } });
  assert('explicit key coalesces', q.length === 1 && q[0].payload.w === 2, JSON.stringify(q));

  // returns the (mutated) queue reference; non-array queue tolerated
  const arr = [];
  assert('returns the same queue reference', enqueueDragPersistence(arr, { endpoint: E, profile: 'p1', payload: {} }) === arr);
  assert('null queue tolerated -> array length 1', enqueueDragPersistence(null, { endpoint: E, profile: 'p1', payload: {} }).length === 1);
  assert('empty op tolerated -> no crash', enqueueDragPersistence([], null).length === 0);
  assert('op with no endpoint/key -> ignored', enqueueDragPersistence([], { payload: {} }).length === 0);
}

console.log('\nResults: ' + passed + ' passed, ' + failed + ' failed, ' + (passed + failed) + ' total');
console.log('STATUS:', failed ? 'FAILURES' : 'ALL TESTS PASSED');
process.exit(failed ? 1 : 0);
