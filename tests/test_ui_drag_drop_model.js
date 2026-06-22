/*
Issues 8 Milestone B/C — drag/drop MODEL pure-fn unit test.

shouldRenderDuringDrag(kind, phase) is the anti-freeze gate (Phase 4 #7): it
decides whether ANY render may run inside a drag/resize gesture phase. The hard
rule (Pass 6 async-UI): no handler does a synchronous full renderTable() /
full-modal rebuild inside a move/over/drop event. Concretely:

  - start / move / end → FALSE for EVERY kind (never render mid-gesture);
  - drop               → TRUE for every kind EXCEPT col-resize (which commits
                          through the cheap colgroup width path, no render).

This eval()s the real fn from the prototype source. Milestone C will add
dragKindFromDataTransfer(types) and shouldAcceptDrop(sourceKind, targetKind) to
THIS file (same extractFunction + eval pattern) — placeholders reserved below.

Run:  node tests/test_ui_drag_drop_model.js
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
const T = (k, p) => shouldRenderDuringDrag(k, p);

// ---------------------------------------------------------------------------
// shouldRenderDuringDrag(kind, phase) — Phase 4 #7 cases
// ---------------------------------------------------------------------------
{
  const src = extractFunction(ui, 'shouldRenderDuringDrag');
  assert('shouldRenderDuringDrag defined in source', !!src, 'missing shouldRenderDuringDrag');
  if (!src) { console.log('\nResults: 0 passed'); process.exit(1); }
  // eslint-disable-next-line no-eval
  eval(src);

  // Contract test cases (Phase 4 #7), verbatim:
  assert('col-reorder / move  -> false (never render mid-gesture)', T('col-reorder', 'move') === false);
  assert('col-reorder / drop  -> true  (rows change order)', T('col-reorder', 'drop') === true);
  assert('chart-config / drop -> true  (scoped settings list)', T('chart-config', 'drop') === true);
  assert('col-resize / move   -> false (rAF width path, no render)', T('col-resize', 'move') === false);
  assert('col-resize / drop   -> false (commits via colgroup, no render)', T('col-resize', 'drop') === false);
  assert('sidebar-vibe / start-> false (never render on start)', T('sidebar-vibe', 'start') === false);
  assert('unknown kind        -> false', T('bogus', 'drop') === false);

  // Strengthening the contract (all phases × the no-render rule):
  // start / move / end are false for EVERY known kind.
  ['col-resize', 'col-reorder', 'sidebar-chart', 'sidebar-vibe', 'chart-config', 'row-to-player', 'file-intake'].forEach(kind => {
    ['start', 'move', 'end'].forEach(phase => {
      assert(kind + ' / ' + phase + ' -> false', T(kind, phase) === false);
    });
  });

  // drop is true for every known kind EXCEPT col-resize.
  const known = ['col-reorder', 'sidebar-chart', 'sidebar-vibe', 'chart-config', 'row-to-player', 'file-intake'];
  known.forEach(kind => {
    assert(kind + ' / drop -> true', T(kind, 'drop') === true);
  });
  assert('col-resize / drop stays false (only kind that does not drop-render)', T('col-resize', 'drop') === false);

  // Degenerate / hostile inputs never throw and never authorize a render.
  assert('null kind -> false', T(null, 'drop') === false);
  assert('undefined kind -> false', T(undefined, 'drop') === false);
  assert('invalid phase -> false', T('col-reorder', 'bogus') === false);
  assert('empty phase -> false', T('col-reorder', '') === false);
}

// ---------------------------------------------------------------------------
// dragKindFromDataTransfer(types) — Phase 4 #1 (dataTransfer MIME key -> kind)
// ---------------------------------------------------------------------------
{
  const s = extractFunction(ui, 'dragKindFromDataTransfer');
  assert('dragKindFromDataTransfer defined', !!s, 'missing');
  if (s) {
    // eslint-disable-next-line no-eval
    eval(s);
    assert('x-lv-col -> col-reorder', dragKindFromDataTransfer(['application/x-lv-col']) === 'col-reorder');
    assert('text/track-id -> row-to-player', dragKindFromDataTransfer(['text/track-id']) === 'row-to-player');
    assert('Files -> file-intake', dragKindFromDataTransfer(['Files']) === 'file-intake');
    assert('x-lv-chartcfg -> chart-config', dragKindFromDataTransfer(['application/x-lv-chartcfg']) === 'chart-config');
    assert('x-lv-chart -> sidebar-chart', dragKindFromDataTransfer(['application/x-lv-chart']) === 'sidebar-chart');
    assert('x-lv-vibe -> sidebar-vibe', dragKindFromDataTransfer(['application/x-lv-vibe']) === 'sidebar-vibe');
    assert('empty -> null', dragKindFromDataTransfer([]) === null);
    assert('unknown key -> null', dragKindFromDataTransfer(['text/plain']) === null);
    // files win over synthetic keys (a native OS drop is never ambiguous)
    assert('files precedence wins over synthetic keys', dragKindFromDataTransfer(['Files', 'application/x-lv-col']) === 'file-intake');
    // case / whitespace robustness
    assert('uppercase FILES -> file-intake', dragKindFromDataTransfer(['FILES']) === 'file-intake');
    assert('whitespace-padded text/track-id -> row-to-player', dragKindFromDataTransfer([' text/track-id ']) === 'row-to-player');
    // array-like (DOMStringList-ish) tolerated
    assert('array-like input tolerated', dragKindFromDataTransfer({ 0: 'application/x-lv-col', length: 1 }) === 'col-reorder');
    assert('null types -> null', dragKindFromDataTransfer(null) === null);
    assert('undefined types -> null', dragKindFromDataTransfer(undefined) === null);
  }
}

// ---------------------------------------------------------------------------
// shouldAcceptDrop(sourceKind, targetKind) — Phase 4 #2 / Phase 3c matrix
// ---------------------------------------------------------------------------
{
  const s = extractFunction(ui, 'shouldAcceptDrop');
  assert('shouldAcceptDrop defined', !!s, 'missing');
  if (s) {
    // eslint-disable-next-line no-eval
    eval(s);
    // contract cases
    assert('col-reorder -> col-reorder accepted', shouldAcceptDrop('col-reorder', 'col-reorder') === true);
    assert('row-to-player -> player accepted', shouldAcceptDrop('row-to-player', 'player') === true);
    assert('col-reorder -> player rejected', shouldAcceptDrop('col-reorder', 'player') === false);
    assert('file-intake -> table accepted', shouldAcceptDrop('file-intake', 'table') === true);
    assert('sidebar-chart -> sidebar-vibe rejected', shouldAcceptDrop('sidebar-chart', 'sidebar-vibe') === false);
    assert('null source rejected (no throw)', shouldAcceptDrop(null, 'col-reorder') === false);
    assert('unknown source rejected (no throw)', shouldAcceptDrop('bogus', 'table') === false);
    // full diagonal: each source accepts exactly its matching target
    const pairs = [['col-reorder','col-reorder'],['sidebar-chart','sidebar-chart'],['sidebar-vibe','sidebar-vibe'],['chart-config','chart-config'],['row-to-player','player'],['file-intake','table']];
    pairs.forEach(p => assert(p[0] + ' -> ' + p[1] + ' accepted', shouldAcceptDrop(p[0], p[1]) === true));
    // cross-target rejections
    assert('sidebar-vibe -> sidebar-chart rejected', shouldAcceptDrop('sidebar-vibe', 'sidebar-chart') === false);
    assert('chart-config -> col-reorder rejected', shouldAcceptDrop('chart-config', 'col-reorder') === false);
    assert('file-intake -> player rejected', shouldAcceptDrop('file-intake', 'player') === false);
    assert('row-to-player -> table rejected', shouldAcceptDrop('row-to-player', 'table') === false);
    assert('undefined source rejected', shouldAcceptDrop(undefined, 'table') === false);
    assert('null target rejected', shouldAcceptDrop('col-reorder', null) === false);
  }
}

// ---------------------------------------------------------------------------
// setSingleSelection(state, id) — Phase 4 #8 (#5 play-on-other-track)
// ---------------------------------------------------------------------------
{
  const s = extractFunction(ui, 'setSingleSelection');
  assert('setSingleSelection defined', !!s, 'missing');
  if (s) {
    // eslint-disable-next-line no-eval
    eval(s);
    const mk = () => ({ selectedTrackIds: ['A', 'B'], selectionAnchorId: 'A', selectedTrackId: 'A' });
    // Phase 4 #8: after a [A,B] selection, setSingleSelection(s,'C')
    const st = mk();
    setSingleSelection(st, 'C');
    assert('clears multi-selection to [C]', JSON.stringify(st.selectedTrackIds) === '["C"]');
    assert('anchor set to C', st.selectionAnchorId === 'C');
    assert('selectedTrackId set to C', st.selectedTrackId === 'C');
    // returns the passed state
    const st2 = mk();
    assert('returns the passed state', setSingleSelection(st2, 'D') === st2);
    // single -> single
    const st3 = { selectedTrackIds: ['X'], selectionAnchorId: 'X', selectedTrackId: 'X' };
    setSingleSelection(st3, 'Y');
    assert('single -> single', JSON.stringify(st3.selectedTrackIds) === '["Y"]');
    // null state tolerated (no throw)
    assert('null state tolerated', setSingleSelection(null, 'Z') === null);
  }
}

// ---------------------------------------------------------------------------
// isSelectionCurrent(token, currentGen) — Phase 4 #9 (#18 stale-sidebar guard)
// ---------------------------------------------------------------------------
{
  const s = extractFunction(ui, 'isSelectionCurrent');
  assert('isSelectionCurrent defined', !!s, 'missing');
  if (s) {
    // eslint-disable-next-line no-eval
    eval(s);
    // Phase 4 #9: current token applies; stale token ignored
    assert('current token applies (5===5)', isSelectionCurrent(5, 5) === true);
    assert('stale token ignored (3!==5)', isSelectionCurrent(3, 5) === false);
    assert('null token ignored', isSelectionCurrent(null, 5) === false);
    assert('null current ignored', isSelectionCurrent(5, null) === false);
    assert('both null ignored', isSelectionCurrent(null, null) === false);
    assert('undefined token ignored', isSelectionCurrent(undefined, 5) === false);
    assert('token 0 vs 0 is current', isSelectionCurrent(0, 0) === true);
    assert('token vs undefined current ignored', isSelectionCurrent(1, undefined) === false);
  }
}

// ---------------------------------------------------------------------------
// insertionIndex(count, pointerOffset, midpoints) — Phase 2.4 (live reorder gap)
// Pure: returns the insertion index [0..count] given each item's midpoint on
// the pointer axis. LEFT half of item i -> i (before it); RIGHT half -> i+1.
// ---------------------------------------------------------------------------
{
  const s = extractFunction(ui, 'insertionIndex');
  assert('insertionIndex defined', !!s, 'missing insertionIndex');
  if (s) {
    // eslint-disable-next-line no-eval
    eval(s);
    const mids = [50, 150, 250];
    assert('pointer before first midpoint -> 0', insertionIndex(3, 0, mids) === 0);
    assert('left half of item 0 (p<mid) -> 0', insertionIndex(3, 25, mids) === 0);
    assert('at item 0 midpoint (not <) -> 1 (right half)', insertionIndex(3, 50, mids) === 1);
    assert('right half of item 0 -> 1', insertionIndex(3, 80, mids) === 1);
    assert('left half of item 1 -> 1', insertionIndex(3, 120, mids) === 1);
    assert('right half of item 1 -> 2', insertionIndex(3, 180, mids) === 2);
    assert('right half of last item -> 3 (end)', insertionIndex(3, 260, mids) === 3);
    assert('pointer way past end -> count', insertionIndex(3, 9999, mids) === 3);
    // degenerate / hostile inputs never throw
    assert('count 0 -> 0', insertionIndex(0, 100, mids) === 0);
    assert('single item, p<mid -> 0', insertionIndex(1, 50, [100]) === 0);
    assert('single item, p>=mid -> 1 (end)', insertionIndex(1, 150, [100]) === 1);
    assert('empty midpoints -> count', insertionIndex(3, 100, []) === 3);
    assert('null midpoints tolerated -> count', insertionIndex(2, 50, null) === 2);
    assert('non-finite pointer -> count (no throw)', insertionIndex(3, NaN, mids) === 3);
    assert('non-finite midpoint skipped -> next finite', insertionIndex(2, 5, [NaN, 10]) === 1);
    assert('negative count -> 0', insertionIndex(-3, 50, mids) === 0);
    assert('returns integer index', Number.isInteger(insertionIndex(3, 73, mids)));
  }
}

// ---------------------------------------------------------------------------
// reorderByInsertion(order, sourceId, idx) — Phase 2.4 (drop matches indicator)
// Pure: place sourceId at insertion index; idx<len -> before order[idx],
// idx===len -> append. Accounts for the removal index shift.
// ---------------------------------------------------------------------------
{
  const s = extractFunction(ui, 'reorderByInsertion');
  assert('reorderByInsertion defined', !!s, 'missing reorderByInsertion');
  if (s) {
    // eslint-disable-next-line no-eval
    eval(s);
    const A = ['A', 'B', 'C', 'D', 'E'];
    const eq = (a, b) => a.join(',') === b.join(',');
    const sameSet = (a, b) => a.length === b.length && a.every(x => b.includes(x));
    // insert C (idx2) before idx4 (before E) -> C lands after D
    let o = A.slice(); reorderByInsertion(o, 'C', 4);
    assert('insert before idx4 lands C before E', eq(o, ['A', 'B', 'D', 'C', 'E']), o.join(','));
    // insert C before idx3 (before D) -> no visual change (C already before D)
    o = A.slice(); reorderByInsertion(o, 'C', 3);
    assert('insert before idx3 keeps C before D (no-op)', eq(o, ['A', 'B', 'C', 'D', 'E']), o.join(','));
    // move A (idx0) to end
    o = A.slice(); reorderByInsertion(o, 'A', 5);
    assert('insert at end (idx=len)', eq(o, ['B', 'C', 'D', 'E', 'A']), o.join(','));
    // move E (idx4) to front
    o = A.slice(); reorderByInsertion(o, 'E', 0);
    assert('insert at front (idx0)', eq(o, ['E', 'A', 'B', 'C', 'D']), o.join(','));
    // idx beyond length clamps to end
    o = A.slice(); reorderByInsertion(o, 'B', 99);
    assert('idx beyond length clamps to end', eq(o, ['A', 'C', 'D', 'E', 'B']), o.join(','));
    // unknown source is a no-op (defensive — must not throw or drop items)
    o = A.slice(); reorderByInsertion(o, 'Z', 2);
    assert('unknown source id -> no-op', eq(o, A), o.join(','));
    // preserves the item set (no drops/dupes)
    o = A.slice(); reorderByInsertion(o, 'C', 4);
    assert('reorder preserves the item set', sameSet(o, A) && o.length === A.length, o.join(','));
    // returns the (mutated) order array
    o = A.slice(); assert('returns the order array', reorderByInsertion(o, 'C', 0) === o);
    // non-array tolerated
    assert('non-array tolerated (no throw)', reorderByInsertion(null, 'A', 0) === null);
  }
}

// ---------------------------------------------------------------------------
// isListDropAllowed(drag, targetKind, targetSectionId) — Phase 9 #D
// Section-scoped drop-allowed predicate for the live list-reorder indicator.
// sidebar-chart / chart-config require the SAME sectionId; sidebar-vibe reorders
// freely among vibes. Drives whether the insertion gap renders (no cross-section
// gap, no chart-over-vibe gap).
// ---------------------------------------------------------------------------
{
  const s = extractFunction(ui, 'isListDropAllowed');
  assert('isListDropAllowed defined', !!s, 'missing');
  if (s) {
    // eslint-disable-next-line no-eval
    eval(s);
    const chartA = { kind: 'sidebar-chart', sectionId: 'apple' };
    const chartB = { kind: 'sidebar-chart', sectionId: 'music' };
    const cfgA = { kind: 'chart-config', sectionId: 'apple' };
    const vibe = { kind: 'sidebar-vibe', sectionId: null };
    // same-section chart allowed
    assert('sidebar-chart same section allowed', isListDropAllowed(chartA, 'sidebar-chart', 'apple') === true);
    // cross-section chart rejected (the #D bug)
    assert('sidebar-chart cross-section rejected', isListDropAllowed(chartA, 'sidebar-chart', 'music') === false);
    assert('sidebar-chart over a different-section chart rejected', isListDropAllowed(chartB, 'sidebar-chart', 'apple') === false);
    // chart-config same section allowed, cross-section rejected
    assert('chart-config same section allowed', isListDropAllowed(cfgA, 'chart-config', 'apple') === true);
    assert('chart-config cross-section rejected', isListDropAllowed(cfgA, 'chart-config', 'music') === false);
    // sidebar-vibe reorders freely among vibes (no section)
    assert('sidebar-vibe over vibe allowed', isListDropAllowed(vibe, 'sidebar-vibe', null) === true);
    // kind mismatch: a chart over a vibe target, and vice versa
    assert('sidebar-chart over vibe rejected', isListDropAllowed(chartA, 'sidebar-vibe', null) === false);
    assert('sidebar-vibe over chart rejected', isListDropAllowed(vibe, 'sidebar-chart', 'apple') === false);
    assert('chart-config over sidebar-chart rejected', isListDropAllowed(cfgA, 'sidebar-chart', 'apple') === false);
    // null / unknown / missing fields → false (no throw)
    assert('null drag rejected (no throw)', isListDropAllowed(null, 'sidebar-vibe', null) === false);
    assert('drag without kind rejected', isListDropAllowed({}, 'sidebar-vibe', null) === false);
    assert('unknown kind rejected', isListDropAllowed({ kind: 'bogus' }, 'bogus', 'apple') === false);
    assert('null target kind rejected', isListDropAllowed(chartA, null, 'apple') === false);
    // sectionId strict equality (not loose/coerced)
    assert('sectionId must match exactly (string)', isListDropAllowed({ kind: 'sidebar-chart', sectionId: 'apple' }, 'sidebar-chart', 'apple') === true);
    assert('sectionId mismatch rejected', isListDropAllowed({ kind: 'sidebar-chart', sectionId: 'apple' }, 'sidebar-chart', 'Apple') === false);
  }
}

console.log('\nResults: ' + passed + ' passed, ' + failed + ' failed, ' + (passed + failed) + ' total');
console.log('STATUS:', failed ? 'FAILURES' : 'ALL TESTS PASSED');
process.exit(failed ? 1 : 0);
