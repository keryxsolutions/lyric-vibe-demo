/*
T6 (Playlists) — pure-fn unit test for the owned/unowned filter predicate.

ownershipFilterMatch(track, mode) is the DOM-free predicate backing the
playlist-view-only All / Owned / Unowned filter. "Owned" reuses hasRealAudioFile
verbatim (a real, non-synthetic file_path — NOT a drop:/chart: synthetic key).
The DOM render can't run headless, but this pure pair CAN, so this locks the
owned/unowned math directly — drift in either direction fails the test.

Run:  node tests/test_ui_ownership_filter.js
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

// ownershipFilterMatch delegates to hasRealAudioFile, so extract + eval both.
const has = extractFunction(ui, 'hasRealAudioFile');
const ofm = extractFunction(ui, 'ownershipFilterMatch');
if (!has) { console.error('FAIL: missing hasRealAudioFile in prototype source'); process.exit(1); }
if (!ofm) { console.error('FAIL: missing ownershipFilterMatch in prototype source'); process.exit(1); }
eval(has + '\n' + ofm); // eslint-disable-line no-eval

let passed = 0, failed = 0;
function assert(name, cond, detail) {
  if (cond) { passed++; console.log('  PASS  ' + name); }
  else { failed++; console.log('  FAIL  ' + name + (detail ? ' — ' + detail : '')); }
}

// ---------------------------------------------------------------------------
// ownershipFilterMatch(track, mode)  — mode ∈ "all" | "owned" | "unowned"
// ---------------------------------------------------------------------------
{
  // Owned = a real, non-synthetic file_path (the L834/L1773 predicate verbatim).
  const owned = { id: 'A', title: 'Alpha', file_path: '/lib/alpha.mp3' };
  // Unowned = a drop: synthetic key (added from Discover before the file exists).
  const dropUnowned = { id: 'D', title: 'Delta', file_path: 'drop:request-123' };
  // Unowned = a chart: synthetic key.
  const chartUnowned = { id: 'C', title: 'Charlie', file_path: 'chart:beatport/100' };
  // No file_path at all (a plain catalog/chart row never ingested) -> unowned.
  const noPath = { id: 'N', title: 'November' };

  // mode "all" -> true for every track (the filter is a no-op).
  assert('all -> true for an owned track', ownershipFilterMatch(owned, 'all') === true);
  assert('all -> true for a drop: track', ownershipFilterMatch(dropUnowned, 'all') === true);
  assert('all -> true for a track without a file_path', ownershipFilterMatch(noPath, 'all') === true);

  // mode "owned" -> only real, non-synthetic file_paths pass.
  assert('owned -> true for a real-path track', ownershipFilterMatch(owned, 'owned') === true);
  assert('owned -> false for a drop: synthetic track', ownershipFilterMatch(dropUnowned, 'owned') === false);
  assert('owned -> false for a chart: synthetic track', ownershipFilterMatch(chartUnowned, 'owned') === false);
  assert('owned -> false when file_path is missing', ownershipFilterMatch(noPath, 'owned') === false);

  // mode "unowned" -> the inverse: drop:/chart:/missing surface (the DJ's
  // acquisition to-do list — tracks bookmarked but not yet on disk).
  assert('unowned -> false for a real-path track', ownershipFilterMatch(owned, 'unowned') === false);
  assert('unowned -> true for a drop: synthetic track', ownershipFilterMatch(dropUnowned, 'unowned') === true);
  assert('unowned -> true for a chart: synthetic track', ownershipFilterMatch(chartUnowned, 'unowned') === true);
  assert('unowned -> true when file_path is missing', ownershipFilterMatch(noPath, 'unowned') === true);

  // Defensive: an unexpected mode must not throw and must default to inclusive
  // (all-like) so a stray value can never blank the playlist.
  assert('unknown mode does not throw and is inclusive (owned)', ownershipFilterMatch(owned, 'bogus') === true);
  assert('unknown mode is inclusive for unowned too', ownershipFilterMatch(dropUnowned, 'bogus') === true);
}

console.log('\nResults: ' + passed + ' passed, ' + failed + ' failed, ' + (passed + failed) + ' total');
console.log('STATUS:', failed ? 'FAILURES' : 'ALL TESTS PASSED');
process.exit(failed ? 1 : 0);
