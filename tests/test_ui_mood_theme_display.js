/*
Issues 8 + HIGH-RISK #3 (Mood/Theme display labels) — pure-fn unit test.

Previous audit marked Mood/Theme columns "complete" via a SOURCE-TEXT contract
(tests/test_ui_contracts.py::test_e3_...) that only proved the atomic-tag helpers
(moodTagsForTrack/themeTagsForTrack/atomicPrefixFilterMatch) EXIST and are wired
into the column + filter defs. It never asserted that the DISPLAYED label omits
the mood_/theme_ prefix, so the bug from docs/issues_8.md survived: rows and
filter dropdowns showed raw "mood_confidence" / "theme_nightlife" instead of
"Confidence" / "Nightlife".

This test extracts the pure helper `displayTagLabel` and asserts prefix
stripping + Title Casing (filter VALUES still carry the prefix — only the human
label is prettified), plus a light source-wiring check that renderCell and the
mood/theme FILTER_DEFS actually call displayTagLabel.

Run:  node tests/test_ui_mood_theme_display.js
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

const fnSrc = extractFunction(ui, 'displayTagLabel');
if (!fnSrc) {
  console.error('FAIL: displayTagLabel not found in prototype source');
  process.exit(1);
}
eval(fnSrc); // eslint-disable-line no-eval

let passed = 0, failed = 0;
function assert(name, cond, detail) {
  if (cond) { passed++; console.log('  PASS  ' + name); }
  else { failed++; console.log('  FAIL  ' + name + (detail ? ' — ' + detail : '')); }
}

// ---------------------------------------------------------------------------
// displayTagLabel — prefix stripping + Title Case (Issues 8 examples).
// ---------------------------------------------------------------------------
assert('mood_sad -> "Sad"', displayTagLabel('mood_sad') === 'Sad', displayTagLabel('mood_sad'));
assert('theme_nightlife -> "Nightlife"', displayTagLabel('theme_nightlife') === 'Nightlife', displayTagLabel('theme_nightlife'));
assert('mood_confidence -> "Confidence"', displayTagLabel('mood_confidence') === 'Confidence');
assert('mood_joyful -> "Joyful"', displayTagLabel('mood_joyful') === 'Joyful');
assert('multi-word mood tag is Title Cased per word', displayTagLabel('mood_high_energy') === 'High Energy', displayTagLabel('mood_high_energy'));
assert('non-prefixed legacy label is still Title Cased', displayTagLabel('joyful') === 'Joyful');
assert('already-display label is untouched', displayTagLabel('Nightlife') === 'Nightlife');
assert('only mood_/theme_ prefixes are stripped (language_ retained, underscores spaced)',
  displayTagLabel('language_clean') === 'Language Clean' && displayTagLabel('language_clean') !== 'Clean',
  displayTagLabel('language_clean'));
assert('null/empty -> empty string', displayTagLabel(null) === '' && displayTagLabel('') === '');

// ---------------------------------------------------------------------------
// Source wiring — displayTagLabel is actually used in the render + filter paths
// (these are DOM render paths that can't run headless, so a wiring check is the
// appropriate layer here; the pure fn above is the behavioral proof).
// ---------------------------------------------------------------------------
assert('renderCell moods branch renders displayTagLabel(mood)',
  /moods\.map\(m=>tagChipHtml\(displayTagLabel\(m\),"mood"\)\)/.test(ui));
assert('renderCell themes branch renders displayTagLabel(theme)',
  /themes\.map\(th=>tagChipHtml\(displayTagLabel\(th\),"theme"\)\)/.test(ui));
assert('moods FILTER_DEF carries an optionLabel that calls displayTagLabel',
  /\{id:"moods",label:"Mood"[^}]*optionLabel:opt=>displayTagLabel\(opt\)/.test(ui));
assert('themes FILTER_DEF carries an optionLabel that calls displayTagLabel',
  /\{id:"themes",label:"Theme"[^}]*optionLabel:opt=>displayTagLabel\(opt\)/.test(ui));
// Filter VALUES must keep the atomic prefix (matching uses prefixed IDs).
assert('moods FILTER_DEF match still uses atomicPrefixFilterMatch mood_',
  /atomicPrefixFilterMatch\(t,"mood_",vals\)/.test(ui));
assert('themes FILTER_DEF match still uses atomicPrefixFilterMatch theme_',
  /atomicPrefixFilterMatch\(t,"theme_",vals\)/.test(ui));

console.log('\nResults: ' + passed + ' passed, ' + failed + ' failed, ' + (passed + failed) + ' total');
console.log('STATUS:', failed ? 'FAILURES' : 'ALL TESTS PASSED');
process.exit(failed ? 1 : 0);
