/*
T3 (Playlists) — pure-fn unit test for playlist member resolution.

resolvePlaylistMembers(members, tracksByPath) maps playlist members (keyed on
file_path, backend-ordered by position) to one displayed row PER member, so
DUPLICATES (the same file_path at two positions) produce two distinct rows each
carrying its own 1-based # position. Members whose file_path is not in the
library index (file moved / not yet ingested) are OMITTED for T3 — their stored
position is preserved on the rows that do resolve (the E-MISSINGFILE badge is a
fast-follow). Backend position is 0-based; it is normalized to 1-based (#) here,
matching the chart # column (which is also 1-based).

The DOM render can't run headless, but this pure helper CAN, so this locks the
member->row math (order preserved, duplicates, omission, position threading)
directly — drift in either direction fails the test.

Run:  node tests/test_ui_playlist_members.js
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

const src = extractFunction(ui, 'resolvePlaylistMembers');
if (!src) {
  console.error('FAIL: missing resolvePlaylistMembers in prototype source');
  process.exit(1);
}
eval(src); // eslint-disable-line no-eval

let passed = 0, failed = 0;
function assert(name, cond, detail) {
  if (cond) { passed++; console.log('  PASS  ' + name); }
  else { failed++; console.log('  FAIL  ' + name + (detail ? ' — ' + detail : '')); }
}

// ---------------------------------------------------------------------------
// resolvePlaylistMembers(members, tracksByPath)
// ---------------------------------------------------------------------------
{
  // Library index: real-path owned rows + a drop:/chart: unowned row.
  const tracksByPath = {
    '/lib/a.mp3': { id: 'A', title: 'Alpha', file_path: '/lib/a.mp3' },
    '/lib/b.mp3': { id: 'B', title: 'Bravo', file_path: '/lib/b.mp3' },
    'drop:chart-x': { id: 'C', title: 'Charlie', file_path: 'drop:chart-x' }
  };

  // (a) order preserved + backend-0-based position threaded through as 1-based.
  const members = [
    { file_path: '/lib/a.mp3', position: 0, added_at: 't0' },
    { file_path: '/lib/b.mp3', position: 1, added_at: 't1' },
    { file_path: 'drop:chart-x', position: 2, added_at: 't2' }
  ];
  const out = resolvePlaylistMembers(members, tracksByPath);
  assert('resolves every member in order',
    out.length === 3 && out[0].id === 'A' && out[1].id === 'B' && out[2].id === 'C',
    out.map(r => r.id).join(','));
  assert('threads backend-0-based position through as 1-based #',
    out[0]._playlistPosition === 1 && out[1]._playlistPosition === 2 && out[2]._playlistPosition === 3,
    out.map(r => r._playlistPosition).join(','));
  assert('copied rows retain base fields (title/file_path)',
    out[0].title === 'Alpha' && out[0].file_path === '/lib/a.mp3', JSON.stringify(out[0]));

  // (b) DUPLICATES: same file_path twice at distinct positions -> two rows, each
  // with its OWN _playlistPosition (a {id:pos} map could not represent this).
  const dup = resolvePlaylistMembers([
    { file_path: '/lib/a.mp3', position: 0, added_at: 't0' },
    { file_path: '/lib/a.mp3', position: 5, added_at: 't5' }
  ], tracksByPath);
  assert('duplicate file_path produces two rows', dup.length === 2, 'len=' + dup.length);
  assert('duplicate rows carry DISTINCT positions (1 and 6)',
    dup[0]._playlistPosition === 1 && dup[1]._playlistPosition === 6,
    dup.map(r => r._playlistPosition).join(','));
  assert('duplicate rows are distinct objects (no shared-position aliasing)',
    dup[0] !== dup[1], 'same object reference');

  // (c) UNRESOLVED member (file not in the library / not yet ingested) is OMITTED
  // for T3, and the stored positions of RESOLVED rows are unaffected (gaps kept).
  const withMissing = resolvePlaylistMembers([
    { file_path: '/lib/a.mp3', position: 0, added_at: 't0' },
    { file_path: '/gone/moved.mp3', position: 1, added_at: 't1' }, // not in index
    { file_path: '/lib/b.mp3', position: 2, added_at: 't2' }
  ], tracksByPath);
  assert('unresolved member omitted (2 of 3 resolve)',
    withMissing.length === 2 && withMissing[0].id === 'A' && withMissing[1].id === 'B',
    withMissing.map(r => r.id).join(','));
  assert('omitted member does NOT shift resolved positions (gaps preserved)',
    withMissing[0]._playlistPosition === 1 && withMissing[1]._playlistPosition === 3,
    withMissing.map(r => r._playlistPosition).join(','));

  // (d) degenerate inputs do not throw / are no-ops.
  assert('null members -> empty', resolvePlaylistMembers(null, tracksByPath).length === 0);
  assert('empty members -> empty', resolvePlaylistMembers([], tracksByPath).length === 0);
  assert('null index -> empty (defensive)', resolvePlaylistMembers(members, null).length === 0);
  assert('member missing file_path is skipped',
    resolvePlaylistMembers([{ position: 0 }, { file_path: '/lib/a.mp3', position: 1 }], tracksByPath).length === 1);
}

console.log('\nResults: ' + passed + ' passed, ' + failed + ' failed, ' + (passed + failed) + ' total');
console.log('STATUS:', failed ? 'FAILURES' : 'ALL TESTS PASSED');
process.exit(failed ? 1 : 0);
