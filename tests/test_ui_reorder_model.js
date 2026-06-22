/*
Issues 8 Milestone B (central state.drag + reorders, #1/#8) — pure-fn unit test.

The column-reorder DROP previously did an inline splice() on state.columnOrder
inside the gesture then a synchronous full renderTable() — the #1 freeze at
1500+ rows. Milestone B routes onColDrop through the shared moveInArray helper
(one model mutation) and defers the single render to rAF. The DOM drop handler
can't run headless, so this test proves the ROUTING two ways:

  1. SOURCE contract: onColDrop delegates to moveInArray(state.columnOrder, …)
     and no longer contains an inline splice() (the old freeze path).
  2. MATH: eval the real moveInArray from source and exercise the column-order
     permutation it produces (items preserved, source relocated) — the same
     helper already locked by tests/test_ui_reorder.js, applied here to the
     column-order path.

Run:  node tests/test_ui_reorder_model.js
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

let passed = 0, failed = 0;
function assert(name, cond, detail) {
  if (cond) { passed++; console.log('  PASS  ' + name); }
  else { failed++; console.log('  FAIL  ' + name + (detail ? ' — ' + detail : '')); }
}

// ---------------------------------------------------------------------------
// 1. SOURCE contract: onColDrop routes through moveInArray (not inline splice)
// ---------------------------------------------------------------------------
{
  const drop = extractFunction(ui, 'onColDrop');
  assert('onColDrop handler defined', !!drop, 'missing onColDrop');
  assert('onColDrop delegates reorder to moveInArray(state.columnOrder, …)',
    !!drop && drop.indexOf('moveInArray(state.columnOrder') >= 0, (drop || '').slice(0, 240));
  // The old freeze path did `order.splice(fromIdx,1); order.splice(toIdx,0,…)`
  // inline. After migration those splices live ONLY inside moveInArray, so the
  // drop handler body must no longer contain a bare splice call.
  assert('onColDrop no longer does an inline splice (delegates to moveInArray)',
    !!drop && !/\bsplice\s*\(/.test(drop), (drop || '').slice(0, 240));
  assert('onColDrop persists via saveColumnLayout',
    !!drop && drop.indexOf('saveColumnLayout(') >= 0, (drop || '').slice(0, 240));
  // In-place DOM reorder (Phase 1 perf #1): onColDrop calls reorderColumnsDOM()
  // and does NOT rebuild the 1511-row table via renderTable().
  assert('onColDrop applies the reorder in-place via reorderColumnsDOM',
    !!drop && drop.indexOf('reorderColumnsDOM(') >= 0, (drop || '').slice(0, 240));
  assert('onColDrop does NOT call renderTable (no full rebuild on drop)',
    !!drop && !/\brenderTable\s*\(/.test(drop), (drop || '').slice(0, 240));
}

// ---------------------------------------------------------------------------
// 2. MATH: moveInArray on a column-order id list (the delegated path)
// ---------------------------------------------------------------------------
{
  const moveSrc = extractFunction(ui, 'moveInArray');
  assert('moveInArray defined in source', !!moveSrc, 'missing moveInArray');
  if (moveSrc) {
    // eslint-disable-next-line no-eval
    eval(moveSrc);
    const COLS = ['cover', 'play', 'title', 'artist', 'album', 'vibes'];
    const sameSet = (a, b) => a.length === b.length && a.every(x => b.includes(x)) && b.every(x => a.includes(x));

    // (a) drag "artist" onto "title" -> relocates artist; every column preserved.
    const o1 = COLS.slice();
    moveInArray(o1, 'artist', 'title');
    assert('col-reorder preserves every column id (no drops/dupes)',
      sameSet(o1, COLS) && o1.length === COLS.length, o1.join(','));
    assert('col-reorder relocates the dragged column (artist no longer at idx 3)',
      o1[3] !== 'artist', o1.join(','));

    // (b) drag the first visible column ("cover") onto the last ("vibes").
    const o2 = COLS.slice();
    moveInArray(o2, 'cover', 'vibes');
    assert('col-reorder cover->vibes preserves all columns',
      sameSet(o2, COLS) && o2.length === COLS.length, o2.join(','));
    assert('col-reorder cover->vibes moves cover off index 0',
      o2[0] !== 'cover', o2.join(','));

    // (c) self-drop is a no-op (order unchanged).
    const o3 = COLS.slice();
    moveInArray(o3, 'title', 'title');
    assert('col-reorder self-drop is a no-op', o3.join(',') === COLS.join(','), o3.join(','));

    // (d) unknown id is a no-op (defensive — must not throw or drop items).
    const o4 = COLS.slice();
    moveInArray(o4, 'nope', 'title');
    assert('col-reorder unknown source id is a no-op', o4.join(',') === COLS.join(','), o4.join(','));
  }
}

// ---------------------------------------------------------------------------
// 3. MATH: moveToEnd (column reorder "drop past the last column" case)
// ---------------------------------------------------------------------------
{
  const src = extractFunction(ui, 'moveToEnd');
  assert('moveToEnd defined in source', !!src, 'missing moveToEnd');
  if (src) {
    // eslint-disable-next-line no-eval
    eval(src);
    const COLS = ['cover', 'play', 'title', 'artist', 'album'];
    const sameSet = (a, b) => a.length === b.length && a.every(x => b.includes(x)) && b.every(x => a.includes(x));

    // move first to end
    const o1 = COLS.slice(); moveToEnd(o1, 'cover');
    assert('moveToEnd cover(first) -> last', o1.join(',') === ['play','title','artist','album','cover'].join(','), o1.join(','));
    assert('moveToEnd preserves item set', sameSet(o1, COLS) && o1.length === COLS.length, o1.join(','));
    // move middle to end
    const o2 = COLS.slice(); moveToEnd(o2, 'title');
    assert('moveToEnd title(mid) -> last', o2.join(',') === ['cover','play','artist','album','title'].join(','), o2.join(','));
    // move already-last -> no-op
    const o3 = COLS.slice(); moveToEnd(o3, 'album');
    assert('moveToEnd already-last is a no-op', o3.join(',') === COLS.join(','), o3.join(','));
    // unknown id -> no-op (no throw, no drop)
    const o4 = COLS.slice(); moveToEnd(o4, 'nope');
    assert('moveToEnd unknown id is a no-op', o4.join(',') === COLS.join(','), o4.join(','));
    // returns the array
    const o5 = COLS.slice(); assert('moveToEnd returns the array', moveToEnd(o5, 'cover') === o5);
    // non-array tolerated
    assert('moveToEnd non-array tolerated (no throw)', moveToEnd(null, 'cover') === null);
  }
}

// ---------------------------------------------------------------------------
// 4. MATH: computeReorder(currentOrder, srcIndex, insertionIndex) — T5 playlist
// member reorder. INDEX-based (duplicate-safe): a playlist may hold the same
// track more than once, so the dragged member is identified by its INDEX, and
// moving the 1st vs the 2nd copy of a track must yield different results.
// ---------------------------------------------------------------------------
{
  const src = extractFunction(ui, 'computeReorder');
  assert('computeReorder defined in source', !!src, 'missing computeReorder');
  if (src) {
    // eslint-disable-next-line no-eval
    eval(src);
    const eq = (a, b) => a.join(',') === b.join(',');
    const sameSet = (a, b) => a.length === b.length && a.every(x => b.includes(x)) && b.every(x => a.includes(x));

    // (a) move A (idx0) to before C (insertionIdx 2) -> B,A,C
    let o = computeReorder(['A', 'B', 'C'], 0, 2);
    assert('move idx0 -> insertion 2 lands B,A,C', eq(o, ['B', 'A', 'C']), o.join(','));
    assert('reorder preserves the item set', sameSet(o, ['A', 'B', 'C']) && o.length === 3, o.join(','));

    // (b) move A (idx0) to end (insertionIdx === length)
    o = computeReorder(['A', 'B', 'C'], 0, 3);
    assert('move idx0 -> end lands B,C,A', eq(o, ['B', 'C', 'A']), o.join(','));

    // (c) move last (idx2) to front (insertionIdx 0)
    o = computeReorder(['A', 'B', 'C'], 2, 0);
    assert('move idx2 -> front lands C,A,B', eq(o, ['C', 'A', 'B']), o.join(','));

    // (d) insertionIdx === srcIndex (drop in place) is a no-op.
    o = computeReorder(['A', 'B', 'C'], 1, 1);
    assert('drop in place (idx1->1) is a no-op', eq(o, ['A', 'B', 'C']), o.join(','));

    // (e) DUPLICATE-SAFE: [A,B,A]. Moving the FIRST A (idx0) vs the SECOND A
    // (idx2) to the same insertion point must produce DIFFERENT orders.
    const moveFirstA = computeReorder(['A', 'B', 'A'], 0, 2);
    const moveSecondA = computeReorder(['A', 'B', 'A'], 2, 2);
    assert('dup: move first A (idx0->2) lands B,A,A', eq(moveFirstA, ['B', 'A', 'A']), moveFirstA.join(','));
    assert('dup: move second A (idx2->2) is a no-op (already at insertion)', eq(moveSecondA, ['A', 'B', 'A']), moveSecondA.join(','));
    assert('dup: the two instances produce different results (index disambiguates)',
      !eq(moveFirstA, moveSecondA), moveFirstA.join(',') + ' vs ' + moveSecondA.join(','));
    assert('dup: result always has distinct 0..n-1 positions implied (set preserved)',
      sameSet(moveFirstA, ['A', 'B', 'A']) && moveFirstA.length === 3, moveFirstA.join(','));

    // (f) insertion beyond length clamps to end.
    o = computeReorder(['A', 'B', 'C'], 0, 99);
    assert('insertionIdx beyond length clamps to end', eq(o, ['B', 'C', 'A']), o.join(','));

    // (g) non-mutating: the input array is untouched.
    const input = ['A', 'B', 'C']; computeReorder(input, 0, 2);
    assert('computeReorder does not mutate the input array', eq(input, ['A', 'B', 'C']), input.join(','));

    // (h) degenerate inputs never throw and are safe.
    assert('out-of-range srcIndex -> unchanged copy', eq(computeReorder(['A', 'B'], 9, 0), ['A', 'B']));
    assert('negative srcIndex -> unchanged copy', eq(computeReorder(['A', 'B'], -1, 0), ['A', 'B']));
    assert('NaN srcIndex -> unchanged copy', eq(computeReorder(['A', 'B'], NaN, 0), ['A', 'B']));
    assert('non-array currentOrder -> []', Array.isArray(computeReorder(null, 0, 0)) && computeReorder(null, 0, 0).length === 0);
    assert('empty currentOrder -> []', computeReorder([], 0, 0).length === 0);
  }
}

console.log('\nResults: ' + passed + ' passed, ' + failed + ' failed, ' + (passed + failed) + ' total');
console.log('STATUS:', failed ? 'FAILURES' : 'ALL TESTS PASSED');
process.exit(failed ? 1 : 0);
