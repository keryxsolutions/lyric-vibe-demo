#!/usr/bin/env node
// Pure-function checks for the Track Match no-match display.
// Run: node tests/test_ui_track_match_display.js
const fs = require('fs');
const path = require('path');

const ui = fs.readFileSync(path.join(__dirname, '..', 'prototypes', 'musicathon_mvp_ui.html'), 'utf8');
let passed = 0;
let failed = 0;
function report(name, ok, detail = '') {
  if (ok) { passed++; console.log(`  PASS  ${name}`); }
  else { failed++; console.log(`  FAIL  ${name}${detail ? ' — ' + detail : ''}`); }
}
function extractFunction(src, name) {
  const re = new RegExp(`function\\s+${name}\\s*\\([^)]*\\)\\s*\\{`);
  const m = src.match(re);
  if (!m) return '';
  let i = m.index + m[0].length - 1;
  let depth = 0;
  for (; i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}') {
      depth--;
      if (depth === 0) return src.slice(m.index, i + 1);
    }
  }
  return '';
}
function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

const rowMatchFn = extractFunction(ui, 'rowMatchForDisplay');
report('rowMatchForDisplay extracted', !!rowMatchFn);
if (rowMatchFn) {
  // eslint-disable-next-line no-eval
  eval(rowMatchFn);
  const noMatchFallback = rowMatchForDisplay({artist: 'Fallback Artist', title: 'Fallback Title'}, 'No Match Found');
  report('missing match block on no-match becomes attempted row identity',
    noMatchFallback.status === 'no_match' &&
    noMatchFallback.attempted.artist === 'Fallback Artist' &&
    noMatchFallback.attempted.title === 'Fallback Title', JSON.stringify(noMatchFallback));
  const matchedFallback = rowMatchForDisplay({artist: 'Known Artist', title: 'Known Title'}, 'Analyzed');
  report('missing match block on matched row still shows matched identity',
    matchedFallback.matched_artist === 'Known Artist' && matchedFallback.matched_title === 'Known Title', JSON.stringify(matchedFallback));
}

const fn = extractFunction(ui, 'matchedDisplay');
report('matchedDisplay extracted', !!fn);
if (fn) {
  // eslint-disable-next-line no-eval
  eval(fn);
  const modern = matchedDisplay({
    artist: 'Display Artist',
    title: 'Display Title',
    match: {status: 'no_match', attempted: {
      artist: 'Raw Artist', title: 'Raw Title',
      normalized_artist: 'raw artist', normalized_title: 'raw title'
    }}
  });
  report('modern no-match prefers normalized attempted query',
    modern === 'No match — tried: raw artist — raw title', modern);

  const legacy = matchedDisplay({
    artist: 'Choka Choka',
    title: 'Choka Choka (MMP Intro Edit)',
    match: {status: 'no_match'}
  });
  report('legacy no-match without attempted falls back to row identity',
    legacy === 'No match — tried: Choka Choka — Choka Choka (MMP Intro Edit)', legacy);

  const veryOld = matchedDisplay({
    artist: 'Choka Choka',
    title: 'Choka Choka (MMP Intro Edit)',
    analysisStatus: 'No Match Found',
    match: {}
  });
  report('older no-match without attempted/status falls back to row identity',
    veryOld === 'No match — tried: Choka Choka — Choka Choka (MMP Intro Edit)', veryOld);

  const matched = matchedDisplay({
    artist: 'Display Artist', title: 'Display Title',
    match: {matched_artist: 'Canonical Artist', matched_title: 'Canonical Title', status: 'matched'}
  });
  report('matched identity still wins over fallback',
    matched === 'Canonical Title — Canonical Artist', matched);
}

const variantFn = extractFunction(ui, 'variantDisplay');
report('variantDisplay extracted', !!variantFn);
if (variantFn) {
  // eslint-disable-next-line no-eval
  eval(variantFn);
  report('canonical/original variant is suppressed', variantDisplay({match: {variant_recovered: false}, variant_kind: 'original'}) === '');
  report('recovered variant remains informative', variantDisplay({match: {variant_recovered: true}}) === 'Recovered via search');
}

console.log(`\nResults: ${passed} passed, ${failed} failed, ${passed + failed} total`);
if (failed) process.exit(1);
