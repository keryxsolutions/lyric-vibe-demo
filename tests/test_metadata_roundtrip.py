"""
LyricVibe QA Plan §4: Metadata Round-Trip Tests
Tests write/read/undo across MP3, M4A, FLAC, AIFF, WAV.

Uses test files from test_data/ and a generated M4A reference file.
All writes target the comment field with managed [LV: ...] blocks.
"""

import filecmp
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from metadata_writeback import Format, MetadataWriteback, WriteTarget

# ── C-WRITEBACK / B1: rating writeback + debounced queue ───────────────────
# The rating/queue/update_track_metadata tests (below) need local_app +
# local_db. local_app opens its SQLite DB at import time, so FORCE LOCAL_DB_PATH
# to a temp file first — we must never touch the user's real ~/.lyricvibe library.
# (Each test file runs in its own process, so this override is self-contained.)
_RT_DB_DIR = Path(tempfile.mkdtemp(prefix="lv_rating_db_"))
os.environ["LOCAL_DB_PATH"] = str(_RT_DB_DIR / "lib.sqlite")
os.environ.setdefault("LYRICVIBE_CLOUD_URL", "http://127.0.0.1:59999")
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
import local_app  # noqa: E402
import local_db  # noqa: E402
from metadata_writeback import RatingWriter  # noqa: E402
from local_app import WritebackQueue, update_track_metadata  # noqa: E402

passed = 0
failed = 0


def report(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}")
        if detail:
            print(f"        {detail}")


TEST_DIR = Path(__file__).parent.parent / "test_data"
WORK_DIR = Path(__file__).parent.parent / "test_work"

FILES = {
    Format.MP3: "Warren G - Regulate (Clean) .mp3",
    Format.M4A: "test_reference.m4a",
    Format.FLAC: "Sammy Porter - Sammy Porter - Elephunk Theme (Ilaiyaraaja - Unakkum Enakkum) -Edit-.flac",
    Format.AIFF: "Shiva+Shakti.aiff",
    Format.WAV: "FINAL titanium vs turn the lights off.wav",
}

LV_TAGS = "Wedding | Heartbreak"
LV_TAGS_UPDATED = "Corporate | Faith Neutral"


def setup_work_dir():
    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR)
    WORK_DIR.mkdir()
    for fmt, fname in FILES.items():
        src = TEST_DIR / fname
        dst = WORK_DIR / f"{fmt.value}_test{Path(fname).suffix}"
        shutil.copy2(str(src), str(dst))
        if not dst.exists():
            print(f"  ERROR: Could not copy {src}")
            return False
    return True


def get_path(fmt: Format) -> str:
    fname = FILES[fmt]
    ext = Path(fname).suffix
    return str(WORK_DIR / f"{fmt.value}_test{ext}")


def cleanup_work_dir():
    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR)


class TestMetadataRoundTrip:
    def run(self):
        print("\n=== §4: Metadata Round-Trip Tests ===\n")

        if not setup_work_dir():
            print("  FATAL: Could not set up work directory")
            return

        try:
            for fmt in Format:
                self._test_format(fmt)
        finally:
            cleanup_work_dir()

    def _test_format(self, fmt: Format):
        print(f"\n--- {fmt.value.upper()} ---")
        path = get_path(fmt)
        wb = MetadataWriteback(target_field=WriteTarget.COMMENT)
        ext = Path(path).suffix

        # Record original state
        original_art = wb.has_artwork(path)
        original_tags = wb.get_all_tag_keys(path)
        original_field = wb.read_field(path)
        original_hash = wb.file_hash(path)

        report(f"{fmt.value}: File opens", os.path.exists(path) and os.path.getsize(path) > 0)

        # Step 1: Preview (dry-run)
        preview = wb.preview(path, tags=LV_TAGS)
        report(
            f"{fmt.value}: Dry-run preview returns insert action",
            preview.action == "insert",
            f"Got action: {preview.action}",
        )
        report(
            f"{fmt.value}: Dry-run does not modify file",
            wb.file_hash(path) == original_hash,
        )

        # Step 2: Write LV block
        result = wb.write(path, tags=LV_TAGS)
        report(
            f"{fmt.value}: Write succeeds",
            result.success,
            f"Error: {result.error}",
        )
        report(
            f"{fmt.value}: Backup created",
            result.backup_path is not None and os.path.exists(result.backup_path) if result.backup_path else False,
            f"backup_path: {result.backup_path}",
        )
        report(
            f"{fmt.value}: Write verified (read-back matches)",
            result.verified,
            f"Expected: {result.value_after!r}, Read: {wb.read_field(path)!r}",
        )

        # Verify LV block present
        field_after_write = wb.read_field(path)
        report(
            f"{fmt.value}: LV block present in field",
            field_after_write is not None and "[LV:" in field_after_write and "Wedding" in field_after_write,
            f"Got: {field_after_write!r}",
        )

        # Verify album art preserved
        report(
            f"{fmt.value}: Album art preserved after write",
            wb.has_artwork(path) == original_art,
            f"Before: {original_art}, After: {wb.has_artwork(path)}",
        )

        # Verify other tags preserved
        tags_after = wb.get_all_tag_keys(path)
        report(
            f"{fmt.value}: Tag count preserved or increased",
            len(tags_after) >= len(original_tags),
            f"Before: {len(original_tags)}, After: {len(tags_after)}",
        )

        # Step 3: Preview update
        preview2 = wb.preview(path, tags=LV_TAGS_UPDATED)
        report(
            f"{fmt.value}: Preview update action",
            preview2.action == "update",
            f"Got: {preview2.action}",
        )

        # Step 4: Update LV block
        result2 = wb.write(path, tags=LV_TAGS_UPDATED)
        report(
            f"{fmt.value}: Update succeeds",
            result2.success,
            f"Error: {result2.error}",
        )
        report(
            f"{fmt.value}: Update verified",
            result2.verified,
        )

        field_after_update = wb.read_field(path)
        report(
            f"{fmt.value}: Updated tags present",
            field_after_update is not None and "Corporate" in field_after_update and "Wedding" not in field_after_update,
            f"Got: {field_after_update!r}",
        )

        # Verify art still preserved after update
        report(
            f"{fmt.value}: Album art preserved after update",
            wb.has_artwork(path) == original_art,
        )

        # Step 5: Remove LV block
        result3 = wb.remove(path)
        report(
            f"{fmt.value}: Remove succeeds",
            result3.success,
            f"Error: {result3.error}",
        )

        field_after_remove = wb.read_field(path)
        report(
            f"{fmt.value}: LV block removed",
            field_after_remove is None or "[LV:" not in field_after_remove,
            f"Got: {field_after_remove!r}",
        )

        # Existing content preserved after remove
        if original_field and original_field.strip():
            preserved = original_field in (field_after_remove or "")
            report(
                f"{fmt.value}: Original content preserved after remove",
                preserved,
                f"Original: {original_field!r}, After: {field_after_remove!r}",
            )

        # Art preserved after remove
        report(
            f"{fmt.value}: Album art preserved after remove",
            wb.has_artwork(path) == original_art,
        )

        # Step 6: Undo — restore from backup
        # First re-write to have something to undo
        result4 = wb.write(path, tags=LV_TAGS)
        if result4.success:
            undo_result = wb.undo(path)
            report(
                f"{fmt.value}: Undo succeeds",
                undo_result.success,
                f"Error: {undo_result.error}",
            )
            undo_field = wb.read_field(path)
            report(
                f"{fmt.value}: Undo restores previous value",
                undo_field == result4.value_before,
                f"Expected: {result4.value_before!r}, Got: {undo_field!r}",
            )

            # Art preserved after undo
            report(
                f"{fmt.value}: Album art preserved after undo",
                wb.has_artwork(path) == original_art,
            )

        # Step 7: File remains playable (size > 0 and format intact)
        report(
            f"{fmt.value}: File has nonzero size after all operations",
            os.path.getsize(path) > 0,
        )
        mf_check = wb.open_file(path)
        report(
            f"{fmt.value}: File still parseable by mutagen",
            mf_check is not None,
        )

        # Step 8: Malformed block rejection
        # Manually write a malformed block, then try to update
        result5 = wb.write(path, tags=LV_TAGS)
        if result5.success:
            mf = wb.open_file(path)
            if mf and mf.tags:
                wb._write_field(mf, fmt, "[LV: broken block without close")
                mf.save()
                result_bad = wb.write(path, tags="Should Fail")
                report(
                    f"{fmt.value}: Rejects write on malformed LV block",
                    not result_bad.success and "malformed" in (result_bad.error or "").lower(),
                    f"Error: {result_bad.error}",
                )
                # Undo the damage
                wb.undo(path)


class TestEdgeCases:
    def run(self):
        print("\n=== §4 Edge Cases ===\n")

        if not setup_work_dir():
            return
        try:
            self._test_empty_field_write()
            self._test_no_tags_wav()
            self._test_write_to_grouping()
            self._test_coexistence_with_mik()
        finally:
            cleanup_work_dir()

    def _test_empty_field_write(self):
        fmt = Format.WAV
        path = get_path(fmt)
        wb = MetadataWriteback(target_field=WriteTarget.COMMENT)

        # WAV starts with no tags — write to empty
        result = wb.write(path, tags="Wedding")
        report(
            "edge: Write to empty field (WAV)",
            result.success,
            f"Error: {result.error}",
        )
        field = wb.read_field(path)
        report(
            "edge: Value read back correctly",
            field == "[LV: Wedding]",
            f"Got: {field!r}",
        )

    def _test_no_tags_wav(self):
        path = get_path(Format.WAV)
        wb = MetadataWriteback(target_field=WriteTarget.COMMENT)
        result = wb.write(path, tags="Test")
        report(
            "edge: Write creates tags on tagless WAV",
            result.success,
            f"Error: {result.error}",
        )

    def _test_write_to_grouping(self):
        fmt = Format.MP3
        path = get_path(fmt)
        wb = MetadataWriteback(target_field=WriteTarget.GROUPING)

        result = wb.write(path, tags="Club Banger")
        report(
            "edge: Write to grouping field (MP3)",
            result.success,
            f"Error: {result.error}",
        )

    def _test_coexistence_with_mik(self):
        """Test that LV block coexists with Mixed In Key data in comment."""
        fmt = Format.MP3
        path = get_path(fmt)
        wb = MetadataWriteback(target_field=WriteTarget.COMMENT)

        # MP3 has key=9A, BPM=95 — simulate MIK comment
        mf = wb.open_file(path)
        if mf and mf.tags:
            wb._write_field(mf, Format.MP3, "9A | Energy 7")
            mf.save()

        result = wb.write(path, tags="Wedding | Heartbreak")
        report(
            "edge: MIK coexistence — write succeeds",
            result.success,
            f"Error: {result.error}",
        )

        field = wb.read_field(path)
        has_lv = "[LV: Wedding | Heartbreak]" in (field or "")
        has_mik = "9A | Energy 7" in (field or "")
        report(
            "edge: MIK coexistence — both LV and MIK data present",
            has_lv and has_mik,
            f"Got: {field!r}",
        )

        # Update should preserve MIK data
        result2 = wb.write(path, tags="Corporate")
        field2 = wb.read_field(path)
        report(
            "edge: MIK coexistence — update preserves MIK data",
            "9A | Energy 7" in (field2 or ""),
            f"Got: {field2!r}",
        )

        # Remove should restore MIK data
        result3 = wb.remove(path)
        field3 = wb.read_field(path)
        report(
            "edge: MIK coexistence — remove restores MIK-only state",
            "9A | Energy 7" in (field3 or "") and "[LV:" not in (field3 or ""),
            f"Got: {field3!r}",
        )


# ── Raw-frame rating helpers (inspect RAW atoms, not LyricVibe's reader) ──────
# MP4 iTunes rating atom. NOTE: the canonical 4-byte atom is `\xa9rtg`
# (b'\xa9rtg'). The spec/plan text `\xa9rtng` is a TYPO (5 bytes — invalid as
# an MP4 atom name; mutagen truncates it). `@vrt` was the first typo. We write
# `\xa9rtg` only.
MP4_RTNG = "\xa9rtg"

# Star -> raw-byte/value maps (LOCKED, spec §4.x).
POPM_STAR_TO_BYTE = {1: 20, 2: 64, 3: 128, 4: 196, 5: 255}   # MP3/AIFF/WAV
MP4_STAR_TO_VALUE = {1: 20, 2: 40, 3: 60, 4: 80, 5: 100}    # M4A \xa9rtg (0-100)


def _raw_popm_byte(path):
    """Read the RAW POPM frame byte directly via mutagen (0-255 or None)."""
    mf = MetadataWriteback.open_file(path)
    tags = getattr(mf, "tags", None)
    if tags is None:
        return None
    getall = getattr(tags, "getall", None)
    frames = list(getall("POPM")) if callable(getall) else []
    return int(frames[0].rating) if frames else None


def _raw_mp4_rtng(path):
    """Read the RAW `\xa9rtg` atom directly via mutagen (0-100 int or None)."""
    from mutagen.mp4 import MP4
    m = MP4(path)
    v = m.tags.get(MP4_RTNG) if m.tags else None
    return int(v[0]) if v else None


def _has_vorbis_rating(path):
    mf = MetadataWriteback.open_file(path)
    tags = getattr(mf, "tags", None)
    if tags is None:
        return False
    return any(str(k).lower() == "rating" for k in tags.keys())


class TestRatingWriteback:
    """B1 (rating filesystem layer) + C-WRITEBACK (debounce/flush).

    Inspects RAW tag frames/atoms — not just LyricVibe's own reader — per spec.
    """

    def run(self):
        print("\n=== §4.x Rating Writeback (POPM / \xa9rtg) ===\n")
        if not setup_work_dir():
            print("  FATAL: Could not set up work directory")
            return
        try:
            self._test_mp3_popm()
            self._test_aiff_wav_popm()
            self._test_m4a_rtng()
            self._test_flac_db_only()
            self._test_debounce_coalesce()
            self._test_flush()
        finally:
            cleanup_work_dir()

    def _test_mp3_popm(self):
        print("\n--- MP3 POPM ---")
        path = get_path(Format.MP3)
        rw = RatingWriter()
        for stars in (1, 2, 3, 4, 5):
            res = rw.write_rating(path, stars)
            byte = _raw_popm_byte(path)
            report(f"mp3: {stars}★ writes raw POPM byte {POPM_STAR_TO_BYTE[stars]}",
                   getattr(res, "success", False) and byte == POPM_STAR_TO_BYTE[stars],
                   f"got byte={byte}")
            report(f"mp3: {stars}★ read_rating round-trips",
                   rw.read_rating(path) == stars, f"got {rw.read_rating(path)}")
        res = rw.write_rating(path, 0)
        report("mp3: 0/unset DELETES the POPM frame",
               getattr(res, "success", False) and _raw_popm_byte(path) is None,
               f"byte after unset={_raw_popm_byte(path)}")
        report("mp3: read_rating None after unset", rw.read_rating(path) is None,
               f"got {rw.read_rating(path)}")

    def _test_aiff_wav_popm(self):
        for fmt in (Format.AIFF, Format.WAV):
            print(f"\n--- {fmt.value.upper()} POPM ---")
            path = get_path(fmt)
            rw = RatingWriter()
            res = rw.write_rating(path, 4)
            byte = _raw_popm_byte(path)
            report(f"{fmt.value}: 4★ writes raw POPM byte 196",
                   getattr(res, "success", False) and byte == 196, f"byte={byte}")
            report(f"{fmt.value}: read_rating round-trips 4",
                   rw.read_rating(path) == 4, f"got {rw.read_rating(path)}")
            rw.write_rating(path, 0)
            report(f"{fmt.value}: unset DELETES POPM frame",
                   _raw_popm_byte(path) is None, f"byte={_raw_popm_byte(path)}")

    def _test_m4a_rtng(self):
        print("\n--- M4A \xa9rtg ---")
        path = get_path(Format.M4A)
        rw = RatingWriter()
        for stars in (1, 2, 3, 4, 5):
            res = rw.write_rating(path, stars)
            val = _raw_mp4_rtng(path)
            report(f"m4a: {stars}★ writes raw \xa9rtg {MP4_STAR_TO_VALUE[stars]}",
                   getattr(res, "success", False) and val == MP4_STAR_TO_VALUE[stars],
                   f"got val={val}")
            report(f"m4a: {stars}★ read_rating round-trips",
                   rw.read_rating(path) == stars, f"got {rw.read_rating(path)}")
        rw.write_rating(path, 0)
        m4tags = getattr(MetadataWriteback.open_file(path), "tags", None) or {}
        report("m4a: unset DELETES \xa9rtg atom",
               _raw_mp4_rtng(path) is None and MP4_RTNG not in m4tags,
               f"val={_raw_mp4_rtng(path)} present={MP4_RTNG in m4tags}")

    def _test_flac_db_only(self):
        print("\n--- FLAC (DB-only, no file tag) ---")
        path = get_path(Format.FLAC)
        rw = RatingWriter()
        res = rw.write_rating(path, 3)
        report("flac: write is a no-op (DB-only)", getattr(res, "success", False),
               f"error={getattr(res, 'error', None)}")
        report("flac: no vorbis RATING written", not _has_vorbis_rating(path))
        report("flac: read_rating is None (DB-only)", rw.read_rating(path) is None,
               f"got {rw.read_rating(path)}")

    def _test_debounce_coalesce(self):
        print("\n--- Debounce coalescing ---")
        path = get_path(Format.MP3)
        q = WritebackQueue(RatingWriter(), debounce_s=0.2)
        for stars in (1, 3, 5):  # three rapid edits → ONE file write
            q.schedule_rating(path, stars)
        time.sleep(0.2 + 0.4)  # past the debounce window + the worker write
        writes = q.write_count(path)
        report("debounce: 3 rapid edits → 1 file write", writes == 1, f"writes={writes}")
        report("debounce: final byte reflects LAST value (5★=255)",
               _raw_popm_byte(path) == 255, f"byte={_raw_popm_byte(path)}")

    def _test_flush(self):
        print("\n--- Flush-on-exit ---")
        path = get_path(Format.WAV)
        q = WritebackQueue(RatingWriter(), debounce_s=60)  # won't fire naturally
        q.schedule_rating(path, 3)
        q.flush()  # explicit shutdown-style drain
        writes = q.write_count(path)
        report("flush: pending write drained immediately", writes == 1, f"writes={writes}")
        report("flush: byte written (3★=128)",
               _raw_popm_byte(path) == 128, f"byte={_raw_popm_byte(path)}")


class TestUpdateTrackMetadata:
    """C-WRITEBACK shared entry point: DB-now, per-field policy, failure state."""

    def run(self):
        print("\n=== §4.x update_track_metadata (DB-now + failure) ===\n")
        if not setup_work_dir():
            return
        try:
            self._test_db_now()
            self._test_write_failure_state()
            self._test_db_only_fields()
        finally:
            cleanup_work_dir()

    def _fresh_db(self):
        conn = local_db.connect(str(_RT_DB_DIR / f"utm_{int(time.time() * 1000)}.sqlite"))
        local_app._conn = conn
        return conn

    def _seed(self, conn, file_path):
        local_db.upsert(conn, file_path, {
            "commontrack_id": 1, "lyric_variant_kind": None,
            "artist": "A", "title": "T", "explicit_level": "Clean",
            "vibes": ["Radio"], "lv_block": "[LV: Radio]",
            "match": {"confidence_band": "auto_accept", "has_lyrics": 1},
        }, lv_written=False)

    def _test_db_now(self):
        # scenario 5: DB reflects rating immediately, before the debounced write.
        conn = self._fresh_db()
        path = get_path(Format.MP3)
        self._seed(conn, path)
        local_app._writeback_queue = WritebackQueue(RatingWriter(), debounce_s=60)
        res = update_track_metadata(path, {"rating": 4})
        row = local_db.get(conn, path)
        report("update_track_metadata returns ok", bool(res.get("ok")), str(res))
        report("update_track_metadata reports rating pending",
               "rating" in (res.get("pending") or []), str(res.get("pending")))
        report("DB reflects rating=4 immediately (DB-now)",
               (row or {}).get("rating") == 4, str((row or {}).get("rating")))

    def _test_write_failure_state(self):
        # scenario 4: bad file path → DB write still ok, write_failed surfaced.
        conn = self._fresh_db()
        bad = str(_RT_DB_DIR / "does_not_exist.mp3")
        self._seed(conn, bad)
        q = WritebackQueue(RatingWriter(), debounce_s=60)
        local_app._writeback_queue = q
        res = update_track_metadata(bad, {"rating": 3})
        row = local_db.get(conn, bad)
        report("failure: update returns ok", bool(res.get("ok")), str(res))
        report("failure: DB write still ok (rating=3)",
               (row or {}).get("rating") == 3, str((row or {}).get("rating")))
        q.flush()  # force the (failing) write now
        st = q.status(bad)
        report("failure: write_failed state surfaced",
               st.get("status") == "write_failed", str(st))

    def _test_db_only_fields(self):
        # moods/themes → DB-only; no file write scheduled.
        conn = self._fresh_db()
        path = get_path(Format.MP3)
        self._seed(conn, path)
        q = WritebackQueue(RatingWriter(), debounce_s=60)
        local_app._writeback_queue = q
        res = update_track_metadata(path, {"moods": ["euphoric"], "themes": ["party"]})
        row = local_db.get(conn, path)
        report("db-only: moods persisted",
               (row or {}).get("moods") == ["euphoric"], str((row or {}).get("moods")))
        report("db-only: themes persisted",
               (row or {}).get("themes") == ["party"], str((row or {}).get("themes")))
        report("db-only: no file write pending",
               not res.get("pending") and q.write_count(path) == 0, str(res))


class TestIntakeRatingReader:
    """#15: the intake POPM reader (scripts/build_matcher_corpus._popm_to_stars,
    wired at local_app /api/add) must be SYMMETRIC with RatingWriter — writing
    N stars then re-adding the file must read N stars back. The legacy Traktor
    boundaries (<=191=4, <=127=3) misread our locked bytes 3★=128 and 4★=196."""

    def run(self):
        import build_matcher_corpus as bmc
        # Locked canonical write bytes must round-trip through the intake reader.
        for stars, byte in [(1,20),(2,64),(3,128),(4,196),(5,255)]:
            got = bmc._popm_to_stars(byte)
            report(f"intake reader: {stars}★ (byte {byte}) reads back {stars}★",
                   got == stars, f"got {got}")
        # Unset must read 0.
        report("intake reader: byte 0 reads 0 (unset)",
               bmc._popm_to_stars(0) == 0, f"got {bmc._popm_to_stars(0)}")


if __name__ == "__main__":
    print("LyricVibe QA §4: Metadata Round-Trip Tests\n")

    TestMetadataRoundTrip().run()
    TestEdgeCases().run()
    TestRatingWriteback().run()
    TestUpdateTrackMetadata().run()
    TestIntakeRatingReader().run()

    print(f"\n{'=' * 50}")
    print(f"Results: {passed} passed, {failed} failed, {passed + failed} total")
    if failed:
        print("STATUS: FAILURES DETECTED")
        sys.exit(1)
    else:
        print("STATUS: ALL TESTS PASSED")
        sys.exit(0)
