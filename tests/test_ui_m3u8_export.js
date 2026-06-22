/*
T7 (Playlists) — pure-fn unit test for the .m3u8 formatter.

formatM3u8Entry(artist,title,absPath) + buildM3u8(entries) are the DOM-free fns
that render the Extended M3U8 text the UI downloads. The backend returns the
OWNED members as {artist,title,path} (absolute file_path; drop:/chart: unowned
members are excluded server-side — they have no file, so they never become
broken/placeholder paths). These fns produce:

  #EXTM3U
  #EXTINF:-1,[Artist] - [Title]
  <absolute path>

The DOM render can't run headless, but this pure pair CAN, so this locks the
format directly: duration is always -1, the path sits on its own line after the
#EXTINF, and the text is UTF-8 WITHOUT BOM (first char is '#', not the BOM
﻿ / bytes 0xEF 0xBB 0xBF). Drift in any direction fails the test.

Run:  node tests/test_ui_m3u8_export.js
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

const fme = extractFunction(ui, 'formatM3u8Entry');
const bm = extractFunction(ui, 'buildM3u8');
if (!fme) { console.error('FAIL: missing formatM3u8Entry in prototype source'); process.exit(1); }
if (!bm) { console.error('FAIL: missing buildM3u8 in prototype source'); process.exit(1); }
eval(fme + '\n' + bm); // eslint-disable-line no-eval

let passed = 0, failed = 0;
function assert(name, cond, detail) {
  if (cond) { passed++; console.log('  PASS  ' + name); }
  else { failed++; console.log('  FAIL  ' + name + (detail ? ' — ' + detail : '')); }
}

// ── formatM3u8Entry: exactly "#EXTINF:-1,[Artist] - [Title]" then the path ──
assert('formatM3u8Entry: EXTINF duration -1 + "Artist - Title" + path line',
  formatM3u8Entry('Daft Punk', 'One More Time', '/Users/d/Music/daft.mp3') ===
    '#EXTINF:-1,Daft Punk - One More Time\n/Users/d/Music/daft.mp3',
  JSON.stringify(formatM3u8Entry('Daft Punk', 'One More Time', '/Users/d/Music/daft.mp3')));
assert('formatM3u8Entry: trims whitespace around artist/title',
  formatM3u8Entry('  A  ', '  B  ', '/p.mp3') === '#EXTINF:-1,A - B\n/p.mp3',
  JSON.stringify(formatM3u8Entry('  A  ', '  B  ', '/p.mp3')));
assert('formatM3u8Entry: null/empty artist+title stay well-formed (owned rows always have them)',
  formatM3u8Entry(null, null, '/p.mp3') === '#EXTINF:-1, - \n/p.mp3',
  JSON.stringify(formatM3u8Entry(null, null, '/p.mp3')));

// ── buildM3u8: #EXTM3U header first, one #EXTINF+path block per owned member ──
const text = buildM3u8([
  { artist: 'Alpha', title: 'One', path: '/m/a.mp3' },
  { artist: 'Bravo', title: 'Two', path: '/m/b.mp3' },
]);
assert('buildM3u8: starts with #EXTM3U', text.indexOf('#EXTM3U') === 0, JSON.stringify(text.slice(0, 16)));
assert('buildM3u8: header is the entire first line', text.split('\n')[0] === '#EXTM3U', text.split('\n')[0]);
assert('buildM3u8: one #EXTINF per entry (2)', (text.match(/#EXTINF:-1,/g) || []).length === 2, text);
assert('buildM3u8: absolute path on its own line right after its #EXTINF',
  /#EXTINF:-1,Alpha - One\n\/m\/a\.mp3/.test(text), text);
assert('buildM3u8: NO BOM (first char code is 0x23 "#", not 0xFEFF)',
  text.charCodeAt(0) === 0x23 && text.charCodeAt(0) !== 0xFEFF, 'first=' + text.charCodeAt(0));
assert('buildM3u8: no BOM bytes anywhere in the text', text.indexOf('﻿') === -1, 'BOM found');
assert('buildM3u8: ends with a single trailing newline', /\n$/.test(text) && !/\n\n$/.test(text), 'trailing newline wrong');
assert('buildM3u8: empty entries → header line only',
  buildM3u8([]) === '#EXTM3U\n', JSON.stringify(buildM3u8([])));
assert('buildM3u8: non-array entries → header line only (defensive)',
  buildM3u8(undefined) === '#EXTM3U\n', JSON.stringify(buildM3u8(undefined)));

// The backend filters owned-only, so the entries list never contains a
// drop:/chart: path; confirm the renderer faithfully emits whatever it is given
// (and an owned-only source yields no synthetic keys).
const ownedOnly = buildM3u8([{ artist: 'A', title: 'T', path: '/m/real.mp3' }]);
assert('buildM3u8: owned-only source yields no drop:/chart: synthetic paths',
  ownedOnly.indexOf('drop:') === -1 && ownedOnly.indexOf('chart:') === -1, ownedOnly);

console.log('\n' + '='.repeat(50));
console.log('Results: ' + passed + ' passed, ' + failed + ' failed, ' + (passed + failed) + ' total');
if (failed) { console.log('STATUS: FAILURES DETECTED'); process.exit(1); }
console.log('STATUS: ALL TESTS PASSED');
process.exit(0);
