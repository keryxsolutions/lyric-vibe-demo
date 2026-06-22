/*
B2 + B3 (Pass 6 §Rating — inline set/unset + Rating filter) — pure-fn unit tests.

There is no JS test runtime in this repo (AGENTS.md). The repo convention for
verifying prototype JS without a browser is literal source-text contracts
(tests/test_ui_contracts.py). For the rating *math* and the widget *markup* we
go one layer further (mirroring tests/test_ui_place_menu.js): this file reads
prototypes/musicathon_mvp_ui.html, extracts the EXACT source of the DOM-free
helpers (normalizeRating, ratingFilterMatch, ratingWidgetHtml) via brace-counting,
and eval()s them — so node exercises the single source of truth (the prototype),
not a duplicated copy. If the prototype drifts, this test fails.

These helpers are DOM-free by contract (they return numbers/booleans/strings and
take plain values), so they run cleanly under node with no window/document.

Run:  node tests/test_ui_rating_filter.js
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

// Eval the single source of truth into this scope (no DOM needed). Order matters:
// normalizeRating must exist before ratingFilterMatch / ratingWidgetHtml reference it.
const normSrc = extractFunction(ui, 'normalizeRating');
const rfmSrc = extractFunction(ui, 'ratingFilterMatch');
const rwhSrc = extractFunction(ui, 'ratingWidgetHtml');
if (!normSrc || !rfmSrc || !rwhSrc) {
  console.error('FAIL: missing one of normalizeRating/ratingFilterMatch/ratingWidgetHtml in prototype source');
  process.exit(1);
}
eval(normSrc); // eslint-disable-line no-eval
eval(rfmSrc);  // eslint-disable-line no-eval
eval(rwhSrc);  // eslint-disable-line no-eval

let passed = 0, failed = 0;
function assert(name, cond, detail) {
  if (cond) { passed++; console.log('  PASS  ' + name); }
  else { failed++; console.log('  FAIL  ' + name + (detail ? ' — ' + detail : '')); }
}

// ---------------------------------------------------------------------------
// ratingFilterMatch(rating, selected) — the §Rating filter match math.
//   rating:   null/0–5 (0 or null = no rating)
//   selected: array of option keys: "none" | "1".."5"
// ---------------------------------------------------------------------------
// (a) rating=4, selected=["4"] → true
assert('(a) rating=4, selected=["4"] passes', ratingFilterMatch(4, ['4']) === true);
// (b) rating=4, selected=["3"] → false
assert('(b) rating=4, selected=["3"] does not pass', ratingFilterMatch(4, ['3']) === false);
// (c) rating=0/null, selected=["none"] → true
assert('(c1) rating=0, selected=["none"] passes', ratingFilterMatch(0, ['none']) === true);
assert('(c2) rating=null, selected=["none"] passes', ratingFilterMatch(null, ['none']) === true);
// (d) rating=0/null, selected=["3"] → false
assert('(d1) rating=0, selected=["3"] does not pass', ratingFilterMatch(0, ['3']) === false);
assert('(d2) rating=null, selected=["3"] does not pass', ratingFilterMatch(null, ['3']) === false);
// (e) empty selected → pass-all (matches applyFilters: empty selection skips the filter)
assert('(e) empty selected is pass-all (true)', ratingFilterMatch(4, []) === true);
assert('(e) empty selected is pass-all for no-rating too', ratingFilterMatch(null, []) === true);

// Extra coverage for the multi-select OR semantics.
assert('rating=5, selected=["none","4","5"] passes (OR)', ratingFilterMatch(5, ['none', '4', '5']) === true);
assert('rating=5, selected=["none","4"] does not pass', ratingFilterMatch(5, ['none', '4']) === false);
assert('rating=null, selected=["none","3"] passes (No rating OR)', ratingFilterMatch(null, ['none', '3']) === true);
assert('rating=2, selected=["1","3"] does not pass', ratingFilterMatch(2, ['1', '3']) === false);

// ---------------------------------------------------------------------------
// normalizeRating(r) — clamps null/0–5 to a 0–5 integer (0 = no rating).
// ---------------------------------------------------------------------------
assert('normalizeRating(null) === 0', normalizeRating(null) === 0);
assert('normalizeRating(0) === 0', normalizeRating(0) === 0);
assert('normalizeRating(4) === 4', normalizeRating(4) === 4);
assert('normalizeRating("3") === 3', normalizeRating('3') === 3);
assert('normalizeRating clamps above 5 to 5', normalizeRating(9) === 5);
assert('normalizeRating clamps below 0 to 0', normalizeRating(-2) === 0);

// ---------------------------------------------------------------------------
// ratingWidgetHtml(t) — DOM-free markup. No-rating shows 5 EMPTY stars (not —).
// ---------------------------------------------------------------------------
{
  const empty = ratingWidgetHtml({ id: 'x', rating: null });
  assert('no-rating widget renders 5 stars', (empty.match(/rating-star/g) || []).length === 5,
    'star count=' + (empty.match(/rating-star/g) || []).length);
  assert('no-rating widget renders ZERO filled stars', (empty.match(/rating-star on/g) || []).length === 0,
    'filled=' + (empty.match(/rating-star on/g) || []).length);
  assert('no-rating widget shows no em-dash', empty.indexOf('—') === -1, empty);

  const three = ratingWidgetHtml({ id: 'x', rating: 3 });
  assert('rating=3 widget renders exactly 3 filled stars', (three.match(/rating-star on/g) || []).length === 3,
    'filled=' + (three.match(/rating-star on/g) || []).length);
  assert('rating=3 widget still renders 5 stars total', (three.match(/rating-star/g) || []).length === 5);

  const five = ratingWidgetHtml({ id: 'abc', rating: 5 });
  assert('widget wires each star to setRating', five.indexOf("setRating('abc'") !== -1, 'no setRating wiring');
}

console.log('\nResults: ' + passed + ' passed, ' + failed + ' failed, ' + (passed + failed) + ' total');
console.log('STATUS:', failed ? 'FAILURES' : 'ALL TESTS PASSED');
process.exit(failed ? 1 : 0);
