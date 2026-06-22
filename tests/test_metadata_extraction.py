"""
LyricVibe metadata-extraction regression tests (issues 1 & 2).

These are FILESYSTEM/integration tests: the whole point is the on-disk tag shape
that easy-mode mutagen hides (MP4 freeform atoms, ID3 TXXX/grouping/publisher
frames). We stamp REAL frames onto tiny copies of test_data/ fixtures with
mutagen, then assert _read_tags() returns the EXACT values we wrote.

Covers:
  - key      — MP3 TKEY + M4A ----:com.apple.iTunes:initialkey (easy-mode hides
               the MP4 atom). Issue 2.
  - energy   — MP3 TXXX:Energy + M4A freeform EnergyLevel (easy-mode hides TXXX).
               FAILS on pre-fix code (energy was always blank). Issue 2.
  - grouping — MP3 TIT1/GRP1 + M4A ©grp; new field, new DB column. FAILS pre-fix
               (unimplemented end-to-end). Issue 2.
  - label    — MP3 TPUB; new field, new DB column. FAILS pre-fix (unimplemented).
               Issue 2.
  - volume   — MP3 ReplayGain track gain (the documented mapping). Issue 2.
  - key vs grouping precedence — a real TKEY must NOT be clobbered by ©grp/TIT1.
  - DB roundtrip — grouping/label persist through local_db.upsert → list/get.
  - added_at  — upsert stamps a non-empty added_at; re-upserting the SAME path
               PRESERVES the original (COALESCE). Issue 1 (backend) regression.

Deterministic + offline. No network, no API key, no wall-clock assertions
(added_at is checked for non-empty + stability, never a specific time).

Run:  .venv/bin/python tests/test_metadata_extraction.py
"""

import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "scripts"))

from build_matcher_corpus import _read_tags  # noqa: E402
import local_db  # noqa: E402

TEST_DIR = REPO / "test_data"
MP3_SRC = TEST_DIR / "Warren G - Regulate (Clean) .mp3"
M4A_SRC = TEST_DIR / "test_reference.m4a"

passed = 0
failed = 0


def report(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}" + (f" — {detail}" if detail else ""))


# ── Fixture builders: stamp real frames onto tiny copies of real containers ───
def make_mp3(work: Path) -> Path:
    """Copy the MP3 fixture and stamp the DJ frames easy-mode hides."""
    from mutagen.id3 import ID3, TKEY, TXXX, TIT1, TPUB, TCOM

    dst = work / "fixture.mp3"
    shutil.copy2(str(MP3_SRC), str(dst))
    try:
        tags = ID3(str(dst))
    except Exception:
        tags = ID3()
    # Clear any pre-existing copies of the frames we assert on, for determinism.
    for fid in ("TKEY", "TIT1", "GRP1", "TPUB", "TCOM"):
        tags.delall(fid)
    tags.delall("TXXX")  # drops any existing Energy/ReplayGain TXXX too
    tags.add(TKEY(encoding=3, text=["8A"]))                       # key
    tags.add(TXXX(encoding=3, desc="Energy", text=["7"]))         # energy (MIK)
    tags.add(TIT1(encoding=3, text=["Peak Time"]))                # grouping
    tags.add(TPUB(encoding=3, text=["Death Row Records"]))        # label
    tags.add(TCOM(encoding=3, text=["Nate Dogg"]))               # composer
    tags.add(TXXX(encoding=3, desc="replaygain_track_gain",
                  text=["-6.50 dB"]))                              # volume
    tags.save(str(dst))
    return dst


def make_m4a(work: Path) -> Path:
    """Copy the M4A fixture and stamp the MP4 freeform atoms easy-mode hides."""
    from mutagen.mp4 import MP4, MP4FreeForm

    dst = work / "fixture.m4a"
    shutil.copy2(str(M4A_SRC), str(dst))
    mp4 = MP4(str(dst))
    mp4["----:com.apple.iTunes:initialkey"] = [MP4FreeForm(b"5A")]       # key
    mp4["----:com.apple.iTunes:EnergyLevel"] = [MP4FreeForm(b"6")]       # energy
    mp4["\xa9grp"] = ["Driving"]                                         # grouping
    mp4["\xa9wrt"] = ["Nate Dogg"]                                       # composer (©wrt)
    mp4.save(str(dst))
    return dst


# ── Extraction assertions (table-driven, EXACT values) ────────────────────────
def test_extraction(work: Path):
    mp3 = make_mp3(work)
    m4a = make_m4a(work)

    mp3_tags = (_read_tags(str(mp3)) or {}).get("tags") or {}
    m4a_tags = (_read_tags(str(m4a)) or {}).get("tags") or {}

    # field, container, actual, expected
    cases = [
        # MP3 — TKEY/TXXX/TIT1/TPUB/ReplayGain, all hidden by easy-mode.
        ("key",      "mp3", mp3_tags.get("key"),      "8A"),
        ("energy",   "mp3", mp3_tags.get("energy"),   "7"),
        ("grouping", "mp3", mp3_tags.get("grouping"), "Peak Time"),
        ("label",    "mp3", mp3_tags.get("label"),    "Death Row Records"),
        ("volume",   "mp3", mp3_tags.get("volume"),   "-6.50 dB"),
        ("composer", "mp3", mp3_tags.get("composer"), "Nate Dogg"),
        # M4A — MP4 freeform atoms (initialkey/EnergyLevel) + ©grp.
        ("key",      "m4a", m4a_tags.get("key"),      "5A"),
        ("energy",   "m4a", m4a_tags.get("energy"),   "6"),
        ("grouping", "m4a", m4a_tags.get("grouping"), "Driving"),
        ("composer", "m4a", m4a_tags.get("composer"), "Nate Dogg"),
    ]
    for field, container, actual, expected in cases:
        report(f"{container} {field} == {expected!r}", actual == expected,
               f"got {actual!r}")

    # key MUST NOT be clobbered by the grouping atom: TKEY "8A" wins over TIT1.
    report("mp3 key not clobbered by grouping",
           mp3_tags.get("key") == "8A" and mp3_tags.get("grouping") == "Peak Time",
           f"key={mp3_tags.get('key')!r} grouping={mp3_tags.get('grouping')!r}")
    report("m4a key not clobbered by ©grp grouping",
           m4a_tags.get("key") == "5A" and m4a_tags.get("grouping") == "Driving",
           f"key={m4a_tags.get('key')!r} grouping={m4a_tags.get('grouping')!r}")


# ── DB roundtrip: grouping/label persist + are exposed ────────────────────────
def test_db_roundtrip(work: Path):
    conn = local_db.connect(str(work / "rt.sqlite"))
    derived = {
        "artist": "Warren G", "title": "Regulate", "grouping": "Peak Time",
        "label": "Death Row Records", "key": "8A", "energy": "7",
    }
    local_db.upsert(conn, "/lib/x.mp3", derived)

    got = local_db.get(conn, "/lib/x.mp3") or {}
    report("DB get() exposes grouping", got.get("grouping") == "Peak Time",
           str(got.get("grouping")))
    report("DB get() exposes label", got.get("label") == "Death Row Records",
           str(got.get("label")))

    rows = local_db.list_tracks(conn)
    row = next((r for r in rows if r["file_path"] == "/lib/x.mp3"), {})
    report("DB list_tracks() exposes grouping",
           row.get("grouping") == "Peak Time", str(row.get("grouping")))
    report("DB list_tracks() exposes label",
           row.get("label") == "Death Row Records", str(row.get("label")))
    conn.close()


# ── added_at regression (issue 1 backend) ─────────────────────────────────────
def test_added_at(work: Path):
    conn = local_db.connect(str(work / "added.sqlite"))
    fp = "/lib/added.mp3"

    local_db.upsert(conn, fp, {"artist": "A", "title": "T"})
    first = local_db.get(conn, fp) or {}
    report("added_at stamped non-empty on insert", bool(first.get("added_at")),
           repr(first.get("added_at")))

    # Pin added_at to a sentinel, then re-upsert the SAME path. COALESCE must
    # preserve the existing value (not overwrite it with the new `now`).
    sentinel = "2000-01-01T00:00:00+0000"
    conn.execute("UPDATE library SET added_at=? WHERE file_path=?", (sentinel, fp))
    conn.commit()
    local_db.upsert(conn, fp, {"artist": "A", "title": "T (re-scan)"})
    again = local_db.get(conn, fp) or {}
    report("re-upsert preserves original added_at (COALESCE)",
           again.get("added_at") == sentinel, repr(again.get("added_at")))
    report("re-upsert still updates other fields",
           again.get("title") == "T (re-scan)", repr(again.get("title")))
    report("exposed row includes added_at", "added_at" in again,
           str(list(again.keys())))
    conn.close()


def main():
    print("Metadata extraction (issues 1 & 2):")
    work = Path(tempfile.mkdtemp(prefix="lv_meta_"))
    try:
        if not MP3_SRC.exists() or not M4A_SRC.exists():
            report("fixtures present", False,
                   f"missing {MP3_SRC if not MP3_SRC.exists() else M4A_SRC}")
        else:
            test_extraction(work)
        test_db_roundtrip(work)
        test_added_at(work)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
