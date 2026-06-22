/*
F2 + F3 (Pass 6 §3.x — Chart/Discover enhancements) — pure-fn unit tests.

There is no JS test runtime in this repo (AGENTS.md). The repo convention for
verifying prototype JS without a browser is literal source-text contracts
(tests/test_ui_contracts.py). For the chart↔library merge *math* and the
vibe-filter *match math* we go one layer further (mirroring
tests/test_ui_rating_filter.js): this file reads
prototypes/musicathon_mvp_ui.html, extracts the EXACT source of the DOM-free
helpers (mergeChartWithLibrary, vibeFilterMatch) via brace-counting, and eval()s
them — so node exercises the single source of truth (the prototype), not a
duplicated copy. If the prototype drifts, this test fails.

These helpers are DOM-free by contract (they return plain objects/booleans and
take plain values), so they run cleanly under node with no window/document.

  F2  mergeChartWithLibrary(chartRow, libraryRow)
      A chart track present in the local library is shown with the local file's
      id3/metadata (and play button) while RETAINING chart_position. Library data
      wins over chart-API data for shared fields; chart identity (id +
      chart_position + chartSeed) is preserved.

  F3  vibeFilterMatch(trackVibes, currentVibe, selected)
      On a vibe view, a track passes iff it matches the CURRENT vibe AND at least
      one selected OTHER vibe: has(currentVibe) && selected.some(v => has(v)).
      currentVibe="" (non-vibe view) → standard OR match over the selection.

Run:  node tests/test_ui_chart_vibe_filters.js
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

const mergeSrc = extractFunction(ui, 'mergeChartWithLibrary');
const vibeSrc = extractFunction(ui, 'vibeFilterMatch');
const atomicByPrefixSrc = extractFunction(ui, 'atomicTagsByPrefix');
const moodTagsSrc = extractFunction(ui, 'moodTagsForTrack');
const themeTagsSrc = extractFunction(ui, 'themeTagsForTrack');
const atomicPrefixMatchSrc = extractFunction(ui, 'atomicPrefixFilterMatch');
const customVibeMatchSrc = extractFunction(ui, 'customVibeMatchesAtomicTags');
if (!mergeSrc || !vibeSrc || !atomicByPrefixSrc || !moodTagsSrc || !themeTagsSrc || !atomicPrefixMatchSrc || !customVibeMatchSrc) {
  console.error('FAIL: missing mergeChartWithLibrary/vibeFilterMatch or Issues 7 atomic-prefix helpers in prototype source');
  process.exit(1);
}
eval(mergeSrc); // eslint-disable-line no-eval
eval(vibeSrc);  // eslint-disable-line no-eval
eval(atomicByPrefixSrc); // eslint-disable-line no-eval
eval(moodTagsSrc);       // eslint-disable-line no-eval
eval(themeTagsSrc);      // eslint-disable-line no-eval
eval(atomicPrefixMatchSrc); // eslint-disable-line no-eval
eval(customVibeMatchSrc); // eslint-disable-line no-eval

let passed = 0, failed = 0;
function assert(name, cond, detail) {
  if (cond) { passed++; console.log('  PASS  ' + name); }
  else { failed++; console.log('  FAIL  ' + name + (detail ? ' — ' + detail : '')); }
}

// ---------------------------------------------------------------------------
// F2 — mergeChartWithLibrary(chartRow, libraryRow)
// ---------------------------------------------------------------------------
{
  const chartRow = {
    id: 'chart_123', chart_position: 5, chartSeed: true,
    title: 'Chart Title', artist: 'Chart Artist', vibes: [{ name: 'Radio' }],
    file_path: '', rating: null,
  };
  const libraryRow = {
    id: 'fp_xyz', title: 'Local Title', artist: 'Local Artist',
    file_path: '/Users/dj/track.mp3', filePath: '/Users/dj/track.mp3',
    rating: 4, vibes: [{ name: 'Wedding' }],
  };

  const merged = mergeChartWithLibrary(chartRow, libraryRow);

  // (a) chart_position is RETAINED (not overwritten by the library row).
  assert('F2 (a) merge retains chart_position', merged.chart_position === 5,
    'chart_position=' + merged.chart_position);
  // (b) library fields win for shared fields (local id3/metadata priority).
  assert('F2 (b) library title wins over chart title', merged.title === 'Local Title', merged.title);
  assert('F2 (b) library artist wins over chart artist', merged.artist === 'Local Artist', merged.artist);
  assert('F2 (b) library rating wins', merged.rating === 4, String(merged.rating));
  assert('F2 (b) library vibes win', Array.isArray(merged.vibes) && merged.vibes[0].name === 'Wedding',
    JSON.stringify(merged.vibes));
  // (c) play button / file_path come from the library (so the row is playable).
  assert('F2 (c) merge carries the library file_path', merged.file_path === '/Users/dj/track.mp3',
    merged.file_path);
  assert('F2 (c) merge carries the library filePath alias', merged.filePath === '/Users/dj/track.mp3',
    merged.filePath);
  // (d) chart identity (id + chartSeed) is preserved so the Position column +
  //     selection still resolve against the chart track id.
  assert('F2 (d) merge keeps the CHART id (not the library id)', merged.id === 'chart_123', merged.id);
  assert('F2 (d) merge keeps chartSeed flag', merged.chartSeed === true, String(merged.chartSeed));

  // (e) no library match → the chart row passes through unchanged.
  const passthrough = mergeChartWithLibrary(chartRow, null);
  assert('F2 (e) null libraryRow passes the chart row through', passthrough === chartRow);
  const passthroughUndef = mergeChartWithLibrary(chartRow, undefined);
  assert('F2 (e) undefined libraryRow passes the chart row through', passthroughUndef === chartRow);

  // (f) does NOT mutate either input (pure).
  assert('F2 (f) chartRow input not mutated', chartRow.title === 'Chart Title' && chartRow.id === 'chart_123');
  assert('F2 (f) libraryRow input not mutated', libraryRow.id === 'fp_xyz');
}

// ---------------------------------------------------------------------------
// F3 — vibeFilterMatch(trackVibes, currentVibe, selected)
//   trackVibes: array of {name} or strings; currentVibe: "" on non-vibe views;
//   selected: the OTHER vibes the user picked in the filter.
// ---------------------------------------------------------------------------
{
  // (a) currentVibe not in trackVibes → false (the track isn't in this vibe view).
  assert('F3 (a) currentVibe absent → false',
    vibeFilterMatch([{ name: 'Wedding' }], 'Radio', ['Uplifting']) === false);
  // (b) currentVibe in trackVibes, selected has a matching vibe → true.
  assert('F3 (b) currentVibe present + selected match → true',
    vibeFilterMatch([{ name: 'Radio' }, { name: 'Uplifting' }], 'Radio', ['Uplifting']) === true);
  // (c) currentVibe in trackVibes, selected has NO match → false.
  assert('F3 (c) currentVibe present + selected no-match → false',
    vibeFilterMatch([{ name: 'Radio' }], 'Radio', ['Uplifting']) === false);
  // (d) AND semantics: currentVibe present but selected EMPTY → does not pass
  //     via the pure fn (applyFilters skips empty filters at runtime, so the
  //     vibe view is not emptied — but the pure match itself follows the spec
  //     formula has(currentVibe) && selected.some(...)).
  assert('F3 (d) currentVibe present + empty selected → false (pure formula)',
    vibeFilterMatch([{ name: 'Radio' }], 'Radio', []) === false);

  // (e) non-vibe view (currentVibe="") → standard OR match over the selection.
  assert('F3 (e1) non-vibe view OR: selected match → true',
    vibeFilterMatch([{ name: 'Uplifting' }], '', ['Uplifting']) === true);
  assert('F3 (e2) non-vibe view OR: selected no-match → false',
    vibeFilterMatch([{ name: 'Radio' }], '', ['Uplifting']) === false);

  // (f) accepts bare-string vibe arrays too (defensive — track.vibes is {name}[]).
  assert('F3 (f) accepts bare-string trackVibes',
    vibeFilterMatch(['Radio', 'Uplifting'], 'Radio', ['Uplifting']) === true);

  // (g) multi-select OR within `selected`: any one matching other vibe suffices.
  assert('F3 (g) multi-select OR: one of several selected matches → true',
    vibeFilterMatch([{ name: 'Radio' }, { name: 'Chill' }], 'Radio', ['Uplifting', 'Chill']) === true);
}

// ---------------------------------------------------------------------------
// Issues 7 S1/S2 — Mood/Theme columns and filters derive from atomic tags
// ---------------------------------------------------------------------------
{
  const track = {
    atomic_tags: ['mood_joyful', 'mood_confidence', 'theme_nightlife', 'language_clean'],
    moods: ['legacy-db-mood'],
    themes: ['legacy-db-theme'],
  };
  assert('I7 S1 atomicTagsByPrefix keeps exact mood_ IDs',
    JSON.stringify(atomicTagsByPrefix(track.atomic_tags, 'mood_')) === JSON.stringify(['mood_confidence', 'mood_joyful']));
  assert('I7 S1 moodTagsForTrack prefers atomic mood_ tags over legacy labels',
    JSON.stringify(moodTagsForTrack(track)) === JSON.stringify(['mood_confidence', 'mood_joyful']),
    JSON.stringify(moodTagsForTrack(track)));
  assert('I7 S1 themeTagsForTrack prefers atomic theme_ tags over legacy labels',
    JSON.stringify(themeTagsForTrack(track)) === JSON.stringify(['theme_nightlife']),
    JSON.stringify(themeTagsForTrack(track)));
  assert('I7 S2 mood filter matches selected atomic mood tag',
    atomicPrefixFilterMatch(track, 'mood_', ['mood_joyful']) === true);
  assert('I7 S2 mood filter rejects absent atomic mood tag',
    atomicPrefixFilterMatch(track, 'mood_', ['mood_sad']) === false);

  const fallback = { atomic_tags: [], moods: ['joyful'], themes: ['nightlife'] };
  assert('I7 S1 fallback keeps persisted mood labels only when no atomic mood tags exist',
    JSON.stringify(moodTagsForTrack(fallback)) === JSON.stringify(['joyful']),
    JSON.stringify(moodTagsForTrack(fallback)));
  assert('I7 S1 fallback keeps persisted theme labels only when no atomic theme tags exist',
    JSON.stringify(themeTagsForTrack(fallback)) === JSON.stringify(['nightlife']),
    JSON.stringify(themeTagsForTrack(fallback)));
}

// ---------------------------------------------------------------------------
// Issues 7 S13 — Custom vibe prefix-group semantics
// ---------------------------------------------------------------------------
{
  const add = ['mood_joyful', 'mood_celebration', 'mood_confidence', 'language_clean'];
  const exclude = ['explicit_language', 'profanity_flag', 'adult_themes', 'sexual_content', 'violence', 'hate_speech', 'substance_use', 'slurs'];
  assert('I7 S13 custom vibe matches mood OR + language AND when no excludes',
    customVibeMatchesAtomicTags(add, exclude, ['mood_celebration', 'language_clean']) === true);
  assert('I7 S13 custom vibe requires every additive prefix group (missing language_clean)',
    customVibeMatchesAtomicTags(add, exclude, ['mood_celebration']) === false);
  assert('I7 S13 custom vibe rejects excluded tag even when additive groups pass',
    customVibeMatchesAtomicTags(add, exclude, ['mood_confidence', 'language_clean', 'violence']) === false);
  assert('I7 S13 custom vibe ORs within same prefix group',
    customVibeMatchesAtomicTags(add, exclude, ['mood_joyful', 'language_clean']) === true);
  assert('I7 S13 custom vibe treats singleton non-prefixed tags as their own AND groups',
    customVibeMatchesAtomicTags(['language_clean', 'faith_neutral'], [], ['language_clean']) === false);
  assert('I7 S13 exclude-only vibe matches unless excluded group is present',
    customVibeMatchesAtomicTags([], ['violence', 'hate_speech'], ['language_clean']) === true &&
    customVibeMatchesAtomicTags([], ['violence', 'hate_speech'], ['hate_speech']) === false);
}

console.log('\nResults: ' + passed + ' passed, ' + failed + ' failed, ' + (passed + failed) + ' total');
console.log('STATUS:', failed ? 'FAILURES' : 'ALL TESTS PASSED');
process.exit(failed ? 1 : 0);
