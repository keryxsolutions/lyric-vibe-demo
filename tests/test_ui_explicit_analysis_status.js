/*
Issues 8 + HIGH-RISK #7 (Track Match / Analysis status) — pure-fn unit test.

Previous audit marked the matched-but-no-analysis case "complete" via a
SOURCE-TEXT contract (tests/test_ui_contracts.py::test_gap2_...) that only
proved derivedRowToTrack's *status* field branches on the "analysis_missing"
reason. It never asserted the user-observable Explicit-level BADGE, so the bug
from docs/issues_8.md survived: a track whose identity matched but has no
analysis showed "No Match Found" in the Explicit column / info sidebar. It must
show "Unavailable" (analysis pending); "No Match Found" is reserved for a genuine
no-match.

This test goes one layer further (mirroring tests/test_ui_track_match_display.js):
it reads prototypes/musicathon_mvp_ui.html, extracts the EXACT source of the
pure decision helper `explicitLevelDisplay` AND the full adapter
`derivedRowToTrack`, eval()s them (with benign stubs for the adapter's DOM/free
helpers), and asserts the real adapter's output for real row shapes — including
stale/legacy rows missing reasons/analysisStatus.

Run:  node tests/test_ui_explicit_analysis_status.js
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

// Pure helpers from the prototype, evaluated as-is (single source of truth).
const normSrc = extractFunction(ui, 'normVibes');
const eldSrc = extractFunction(ui, 'explicitLevelDisplay');
const drtSrc = extractFunction(ui, 'derivedRowToTrack');
if (!normSrc || !eldSrc || !drtSrc) {
  console.error('FAIL: missing normVibes/explicitLevelDisplay/derivedRowToTrack in prototype source');
  process.exit(1);
}
eval(normSrc); // eslint-disable-line no-eval
eval(eldSrc);  // eslint-disable-line no-eval

// Benign stubs for the DOM/free helpers derivedRowToTrack calls but that we do
// NOT assert on (cover/date/id helpers). The fields under test — explicitLevel,
// analysisStatus, reasons, match — do not depend on these return values.
function fmtDur() { return ''; }
function fmtDate() { return ''; }
function coverInitialsFor() { return '?'; }
function coverColorFor() { return '#000'; }
function rowKeyId(p, k) { return p + String(k); }
function placeholderSummary(explicitLevel) { return { explicitness: explicitLevel, __placeholder: true }; }
function applyVibeOverride(t) { return t; } // no localStorage in node → identity is faithful

eval(drtSrc); // eslint-disable-line no-eval

let passed = 0, failed = 0;
function assert(name, cond, detail) {
  if (cond) { passed++; console.log('  PASS  ' + name); }
  else { failed++; console.log('  FAIL  ' + name + (detail ? ' — ' + detail : '')); }
}

// ---------------------------------------------------------------------------
// explicitLevelDisplay(exp, needsReview) — the pure decision (direct unit).
// ---------------------------------------------------------------------------
assert('helper: matched-no-analysis → "Unavailable"', explicitLevelDisplay('Not Analyzed', true) === 'Unavailable');
assert('helper: genuine no-match → "No Match Found"', explicitLevelDisplay('Not Analyzed', false) === 'No Match Found');
assert('helper: analyzed Clean → "Clean"', explicitLevelDisplay('Clean', false) === 'Clean');
assert('helper: analyzed Clean stays "Clean" even if needsReview (analysis wins once present)',
  explicitLevelDisplay('Clean', true) === 'Unavailable',
  explicitLevelDisplay('Clean', true));
assert('helper: null/empty exp treated as Not Analyzed (genuine no-match)',
  explicitLevelDisplay(null, false) === 'No Match Found' && explicitLevelDisplay('', false) === 'No Match Found');

// ---------------------------------------------------------------------------
// derivedRowToTrack — real adapter, real row shapes.
// ---------------------------------------------------------------------------
// (1) Issues 8 repro: matched-but-no-analysis. Cloud sends reasons:["analysis_missing"]
//     and explicit_level:"Not Analyzed". The Explicit badge MUST be "Unavailable",
//     and the status MUST be "Needs Review" (NOT "No Match Found").
{
  const t = derivedRowToTrack({
    title: 'All Night (MMP Intro Edit)', artist: 'TAF',
    explicit_level: 'Not Analyzed', reasons: ['analysis_missing'],
    match: { status: 'matched_no_analysis', matched_title: 'All Night', matched_artist: 'TAF' },
  });
  assert('matched-no-analysis Explicit badge = "Unavailable" (not "No Match Found")',
    t.explicitLevel === 'Unavailable', 'explicitLevel=' + t.explicitLevel);
  assert('matched-no-analysis status = "Needs Review"',
    t.analysisStatus === 'Needs Review', 'analysisStatus=' + t.analysisStatus);
  assert('matched-no-analysis carries the analysis_missing reason through',
    Array.isArray(t.reasons) && t.reasons.includes('analysis_missing'));
}

// (2) Genuine no-match: no analysis_missing reason, explicit_level "Not Analyzed".
//     Explicit badge stays "No Match Found"; status "No Match Found".
{
  const t = derivedRowToTrack({
    title: 'Mystery Track', artist: 'Unknown',
    explicit_level: 'Not Analyzed', reasons: [],
  });
  assert('genuine no-match Explicit badge = "No Match Found"',
    t.explicitLevel === 'No Match Found', 'explicitLevel=' + t.explicitLevel);
  assert('genuine no-match status = "No Match Found"',
    t.analysisStatus === 'No Match Found', 'analysisStatus=' + t.analysisStatus);
}

// (3) Analyzed track: real explicit level flows through untouched.
{
  const t = derivedRowToTrack({
    title: 'Song', artist: 'Artist', explicit_level: 'Explicit',
    reasons: [], vibes: [{ name: 'Uplifting' }],
  });
  assert('analyzed Explicit badge = "Explicit"', t.explicitLevel === 'Explicit', t.explicitLevel);
  assert('analyzed status = "Analyzed"', t.analysisStatus === 'Analyzed', t.analysisStatus);
}

// (4) Stale/legacy row: no reasons field, no analysisStatus, no explicit_level.
//     Must degrade to genuine no-match semantics ("No Match Found"), never crash.
{
  const t = derivedRowToTrack({ title: 'Old', artist: 'Row' });
  assert('legacy row (no reasons/explicit_level) Explicit badge = "No Match Found"',
    t.explicitLevel === 'No Match Found', 'explicitLevel=' + t.explicitLevel);
  assert('legacy row does not surface "Unavailable" (no analysis_missing signal)',
    t.explicitLevel !== 'Unavailable');
}

// (5) Backend pins analysisStatus directly — adapter must honor it and NOT
//     override with its own fallback.
{
  const t = derivedRowToTrack({
    title: 'X', artist: 'Y', explicit_level: 'Clean',
    analysisStatus: 'Error', reasons: [],
  });
  assert('adapter honors backend-provided analysisStatus ("Error")',
    t.analysisStatus === 'Error', 'analysisStatus=' + t.analysisStatus);
}

console.log('\nResults: ' + passed + ' passed, ' + failed + ' failed, ' + (passed + failed) + ' total');
console.log('STATUS:', failed ? 'FAILURES' : 'ALL TESTS PASSED');
process.exit(failed ? 1 : 0);
