"""
LyricVibe Phase 3 endpoint + migration tests.

Covers the new live-UI surface (spec §3/§10):
  - /api/health advertises ``capabilities`` on both apps (UI gating).
  - /api/charts returns the category/track shape; empty (never 500) when the
    fixtures dir is missing.
  - /api/detail returns the spec-§10 display whitelist and contains NONE of the
    Musixmatch-licensed raw fields (description prose, moderation scores,
    explicit_expressions) — and never persists to the server DB.
  - local_db migration is idempotent (connect twice on the same file) and the
    new DJ-metadata columns are queryable.
  - the NaN-sink-last sort behavior (NEW-11 fix) via a Python port of applySort.

Mirrors the repo's custom ``report()`` harness (no pytest); uses FastAPI
``TestClient``. Env overrides are set BEFORE importing the app modules so they
connect/seed against temp DBs (both apps open their DB at import time).

Run:  .venv/bin/python tests/test_phase3_endpoints.py
"""

import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "scripts"))

# ── Env MUST be set before importing the apps (they connect + seed at import) ─
_tmp = Path(tempfile.mkdtemp(prefix="lv_phase3_"))
os.environ["SERVER_DB_PATH"] = str(_tmp / "srv.sqlite")
os.environ["LOCAL_DB_PATH"] = str(_tmp / "lib.sqlite")
os.environ["LYRICVIBE_SEED_PATH"] = str(_tmp / "no_seed.json")  # skip demo seeding
os.environ["LYRICVIBE_CLOUD_URL"] = "http://127.0.0.1:59999"   # cloud unreachable
os.environ.pop("MUSIXMATCH_API_KEY", None)                      # deterministic, no live calls
os.environ["LYRICVIBE_LOG_DIR"] = str(_tmp / "logs")           # C3: rolling log → temp (deterministic)

from fastapi.testclient import TestClient  # noqa: E402

import cloud_app  # noqa: E402
import local_app  # noqa: E402
import local_db  # noqa: E402
import charts_loader  # noqa: E402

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


CLOUD = TestClient(cloud_app.app)
LOCAL = TestClient(local_app.app)

# Keys that must NEVER appear in /api/detail output (spec §10: Musixmatch-
# licensed raw analysis, already collapsed into derived tags by the classifier).
_FORBIDDEN_DETAIL_KEYS = {"description", "categories", "score", "explicit_expressions",
                          "needs_moderation", "main_moods", "main_themes"}


def _reset_local_db(name):
    local_app._conn = local_db.connect(str(_tmp / f"{name}.sqlite"))
    return local_app._conn


def _canonical_match(title="Canonical Title", artist="Canonical Artist", cid=777):
    return {
        "commontrack_id": cid,
        "artist": artist,
        "title": title,
        "explicit_level": "Clean",
        "lyric_variant_kind": "original",
        "vibes": ["Radio"],
        "atomic_tags": ["explicit_clean"],
        "reasons": ["Clean language"],
        "lv_block": "[LV: Radio]",
        "match": {
            "matched_artist": artist,
            "matched_title": title,
            "confidence_band": "auto_accept",
            "has_lyrics": 1,
            "variant_recovered": False,
        },
    }


# ── /api/health capabilities ──────────────────────────────────────────────────
def test_health_capabilities():
    ch = CLOUD.get("/api/health").json()
    report("cloud health.capabilities", ch.get("capabilities") == {"writeback": False, "fileDialog": False},
           str(ch.get("capabilities")))
    report("cloud health.mode=cloud", ch.get("mode") == "cloud", str(ch.get("mode")))

    lh = LOCAL.get("/api/health").json()
    report("local health.capabilities", lh.get("capabilities") == {"writeback": True, "fileDialog": True},
           str(lh.get("capabilities")))
    report("local health.mode=local", lh.get("mode") == "local", str(lh.get("mode")))


# ── /api/charts ────────────────────────────────────────────────────────────────
def test_charts_shape():
    payload = charts_loader.load()
    report("charts has categories", isinstance(payload.get("categories"), list) and len(payload["categories"]) > 0)
    report("charts has tracks pools", isinstance(payload.get("tracks"), dict) and len(payload["tracks"]) > 0)
    cat_ids = {c["id"] for c in payload["categories"]}
    report("charts has the 3 sources", cat_ids == {"apple", "itunes", "musixmatch"}, str(cat_ids))
    # every trackId referenced by a chart resolves to a track in some pool
    all_pool_tracks = {t["id"] for pool in payload["tracks"].values() for t in pool}
    refs = {tid for c in payload["categories"] for ch in c["charts"] for tid in ch["trackIds"]}
    report("charts trackIds resolve to pool tracks", refs.issubset(all_pool_tracks),
           f"{len(refs - all_pool_tracks)} dangling")


def test_charts_endpoint():
    r = CLOUD.get("/api/charts")
    report("cloud /api/charts 200", r.status_code == 200, r.text)
    j = r.json()
    report("cloud /api/charts returns categories", isinstance(j.get("categories"), list))


def test_charts_missing_dir_empty():
    os.environ["LYRICVIBE_CHARTS_DIR"] = str(_tmp / "no_charts_here")
    try:
        payload = charts_loader.load()
        report("charts missing dir → no categories (no raise)",
               payload.get("categories") == [], str(payload.get("categories"))[:120])
        report("charts missing dir → all pools empty",
               all(len(v) == 0 for v in payload.get("tracks", {}).values()), str(payload)[:120])
    finally:
        os.environ.pop("LYRICVIBE_CHARTS_DIR", None)  # restore default for other tests


# ── /api/detail (spec §10 whitelist) ───────────────────────────────────────────
def test_detail_no_match():
    r = CLOUD.get("/api/detail", params={"artist": "Nonexistent Artist XYZ", "title": "No Such Song 999"})
    report("detail no-match is 404 (not 500)", r.status_code in (404, 502), f"got {r.status_code}")


def test_detail_whitelist_structure():
    # Build the subset from a representative analysis dict + assert the §10
    # whitelist: forbidden raw keys absent, allowed display keys present.
    sample_analysis = {
        "rating": {"audience": "PG", "descriptor": "Music", "description": "PROSE TO DROP"},
        "moderation": {"needs_moderation": True, "categories": [{"category": "x", "score": 0.9, "is_present": True}],
                       "description": "PROSE TO DROP"},
        "explicitness": {"explicit_expressions": [{"severity": "high", "text": "DARNEXPLICIT"}], "description": "PROSE TO DROP"},
        "meaning": {"explanation": "A short summary", "description": "PROSE TO DROP"},
        "moods": {"main_moods": ["love", "heartbreak"], "description": "PROSE TO DROP"},
        "themes": {"main_themes": [{"theme": "gangsta lifestyle", "quotes": ["LYRIC SNIPPET ONE", "LYRIC SNIPPET TWO"]}],
                   "description": "PROSE TO DROP"},
        "religion": {"has_references": True, "referenced_religions": ["christianity"], "description": "PROSE TO DROP"},
    }
    subset = cloud_app._detail_subset(sample_analysis, {"track_language": "en"})
    flat = json.dumps(subset)
    report("detail subset drops forbidden raw keys",
           not any(k in subset for k in _FORBIDDEN_DETAIL_KEYS), str(subset))
    report("detail drops theme lyric quotes",
           "LYRIC SNIPPET" not in flat and subset["themes"] == ["gangsta lifestyle"], str(subset.get("themes")))
    report("detail drops explicit_expression text",
           "DARNEXPLICIT" not in flat, flat[:120])
    report("detail subset has mood/themes/meaning/referenced_religions",
           all(k in subset for k in ("mood", "themes", "meaning", "referenced_religions", "moderation", "rating")),
           str(subset))
    report("detail moderation is a label (not raw scores)",
           subset["moderation"] in ("Needs review", "Low risk"), str(subset.get("moderation")))
    report("detail rating is audience-only",
           subset["rating"] == {"audience": "PG"}, str(subset.get("rating")))
    report("detail empty analysis → {}", cloud_app._detail_subset(None, {}) == {})


def test_detail_never_persists():
    """Calling detail must not add rows to the server DB (spec §10)."""
    before = len(cloud_app.server_db.list_tracks(cloud_app._conn))
    # no match → no persistence path; even a hypothetical match must not put().
    CLOUD.get("/api/detail", params={"artist": "X", "title": "Y"})
    after = len(cloud_app.server_db.list_tracks(cloud_app._conn))
    report("detail does not persist to server DB", before == after, f"{before} → {after}")


# ── local_db migration ──────────────────────────────────────────────────────────
def test_migration_idempotent():
    # connect() runs _migrate; calling it twice on the same file must not raise.
    p = str(_tmp / "mig.sqlite")
    c1 = local_db.connect(p)
    rows1 = c1.execute("SELECT * FROM library LIMIT 1").fetchall()
    c2 = local_db.connect(p)  # second connect → re-runs ALTERs (all 'duplicate column')
    cols = [r[1] for r in c2.execute("PRAGMA table_info(library)").fetchall()]
    report("migration idempotent (connect twice, no raise)", True)
    for needed in ("album", "year", "genre", "duration", "bpm", "musical_key", "energy"):
        report(f"column {needed} present", needed in cols, str(cols))


def test_upsert_roundtrip_dj_metadata():
    p = str(_tmp / "rt.sqlite")
    conn = local_db.connect(p)
    derived = {"commontrack_id": 1, "lyric_variant_kind": None, "artist": "A", "title": "T",
               "explicit_level": "Clean", "vibes": ["Radio"], "lv_block": "[LV: Radio]",
               "album": "Alb", "year": "2024", "genre": "Pop", "duration": 200.0,
               "bpm": "120", "key": "8A", "energy": "7"}
    local_db.upsert(conn, "/x.mp3", derived, lv_written=True)
    row = local_db.get(conn, "/x.mp3")
    report("upsert→row roundtrips duration", row["duration"] == 200.0, str(row.get("duration")))
    report("row exposes key (not musical_key)", row["key"] == "8A", str(row.get("key")))
    report("row roundtrips bpm/energy/genre", row["bpm"] == "120" and row["energy"] == "7" and row["genre"] == "Pop",
           str({k: row.get(k) for k in ("bpm", "energy", "genre")}))


# ── sort NaN-sink (NEW-11 fix) — Python port ───────────────────────────────────
def _num_or(v):
    try:
        n = float(v)
        return n
    except (TypeError, ValueError):
        return float("nan")


def _apply_sort(items, field, asc):
    NUMERIC = {"bpm", "energy", "year"}
    NUMERIC_OR_DUR = {"duration", "bpm", "energy", "year"}
    dir_ = 1 if asc else -1

    def parse_dur(s):
        if not s:
            return float("nan")
        p = str(s).split(":")
        try:
            return (int(p[0]) or 0) * 60 + (int(p[1]) if len(p) > 1 else 0)
        except ValueError:
            return float("nan")

    def keypair(a, b):
        va, vb = a.get(field), b.get(field)
        if field == "duration":
            va, vb = parse_dur(va), parse_dur(vb)
        elif field in NUMERIC:
            va, vb = _num_or(va), _num_or(vb)
        if field in NUMERIC_OR_DUR:
            am, bm = va != va, vb != vb  # NaN check
            if am and bm:
                return 0
            if am:
                return 1
            if bm:
                return -1
            return (va - vb) * dir_
        va, vb = va or "", vb or ""
        s = str(va)
        t = str(vb)
        return (s < t) * -1 + (s > t)  # not used for numeric fields

    import functools
    return sorted(items, key=functools.cmp_to_key(keypair))


def test_sort_nan_sink():
    # mix of present and missing BPM; descending must still sink the missing
    items = [{"id": "a", "bpm": 120}, {"id": "b", "bpm": ""}, {"id": "c", "bpm": 90}, {"id": "d", "bpm": None}]
    desc = _apply_sort(items, "bpm", asc=False)
    ids = [t["id"] for t in desc]
    # present values sorted desc (120, 90), missing (b, d) sink last regardless
    report("desc sort sinks missing BPM last", ids[:2] == ["a", "c"] and set(ids[2:]) == {"b", "d"}, str(ids))
    asc = _apply_sort(items, "bpm", asc=True)
    ids_asc = [t["id"] for t in asc]
    report("asc sort also sinks missing BPM last", ids_asc[:2] == ["c", "a"] and set(ids_asc[2:]) == {"b", "d"}, str(ids_asc))


def test_sort_duration_empty():
    items = [{"id": "a", "duration": "5:00"}, {"id": "b", "duration": ""}, {"id": "c", "duration": "3:00"}]
    desc = _apply_sort(items, "duration", asc=False)
    report("desc duration sinks empty last", [t["id"] for t in desc] == ["a", "c", "b"], str([t["id"] for t in desc]))


# ── Pass-2: rating, remove, local charts, settings writeback ───────────────────
def test_rating_roundtrip():
    p = str(_tmp / "rating.sqlite")
    conn = local_db.connect(p)
    derived = {"commontrack_id": 9, "lyric_variant_kind": None, "artist": "A", "title": "T",
               "explicit_level": "Clean", "vibes": ["Radio"], "lv_block": "[LV: Radio]",
               "rating": 4, "match": {"confidence_band": "auto_accept", "has_lyrics": 1}}
    local_db.upsert(conn, "/r.mp3", derived, lv_written=True)
    row = local_db.get(conn, "/r.mp3")
    report("rating roundtrips", row["rating"] == 4, str(row.get("rating")))
    report("match.confidence_band roundtrips",
           (row.get("match") or {}).get("confidence_band") == "auto_accept", str(row.get("match")))


# ── Local intake regressions: ID3 display truth, synthetic keys, drop paths ────
def test_add_preserves_file_display_title_vs_canonical_match():
    _reset_local_db("add_display_truth")
    audio = _tmp / "Justin Bieber - Beauty And A Beat (Intro Clean).mp3"
    audio.write_bytes(b"not real audio; _read_tags is stubbed for endpoint behavior")
    original_cloud_add = local_app._cloud_add
    original_read_tags = local_app._read_tags
    try:
        local_app._cloud_add = lambda metadata: _canonical_match(
            title="Beauty and a Beat", artist="Justin Bieber", cid=1001
        )
        local_app._read_tags = lambda fp: {
            "tags": {
                "artist": "Justin Bieber",
                "title": "Beauty And A Beat (Intro Clean)",
                "isrc": "USUM71205367",
            },
            "filename": audio.name,
            "audio": {"duration_s": 211.0, "container": "mp3", "bitrate": 320000, "sample_rate": 44100},
            "size_bytes": audio.stat().st_size,
        }
        r = LOCAL.post("/api/add", json={"file_path": str(audio), "writeback": False})
        j = r.json()
        row = local_db.get(local_app._conn, str(audio))
        report("/api/add 200 for display-truth fixture", r.status_code == 200, r.text)
        report("/api/add keeps file/ID3 title with variant",
               j.get("title") == "Beauty And A Beat (Intro Clean)" and row.get("title") == "Beauty And A Beat (Intro Clean)",
               str({"response": j.get("title"), "row": row.get("title")}))
        report("/api/add keeps canonical title only in match",
               (row.get("match") or {}).get("matched_title") == "Beauty and a Beat", str(row.get("match")))
        report("/api/add exposes real file_path",
               row.get("file_path") == str(audio), str(row.get("file_path")))
    finally:
        local_app._cloud_add = original_cloud_add
        local_app._read_tags = original_read_tags


def test_add_rejects_unsupported_and_drm_files():
    _reset_local_db("add_reject_unsupported")
    txt = _tmp / "not-a-track.txt"
    m4p = _tmp / "locked.m4p"
    txt.write_text("not audio")
    m4p.write_bytes(b"drm-ish")
    r_txt = LOCAL.post("/api/add", json={"file_path": str(txt), "writeback": False})
    r_m4p = LOCAL.post("/api/add", json={"file_path": str(m4p), "writeback": False})
    report("/api/add rejects unsupported extension",
           r_txt.status_code == 415 and "unsupported" in r_txt.text.lower(), f"{r_txt.status_code} {r_txt.text}")
    report("/api/add rejects .m4p DRM extension",
           r_m4p.status_code == 415 and "m4p" in r_m4p.text.lower(), f"{r_m4p.status_code} {r_m4p.text}")
    report("/api/add unsupported files not persisted",
           local_db.list_tracks(local_app._conn) == [], str(local_db.list_tracks(local_app._conn)))


def test_ingest_preserves_payload_display_identity_on_match():
    _reset_local_db("ingest_display_truth")
    original_cloud_add = local_app._cloud_add
    try:
        local_app._cloud_add = lambda metadata: _canonical_match(
            title="Beauty and a Beat", artist="Justin Bieber", cid=1002
        )
        payload = {
            "artist": "Justin Bieber",
            "title": "Beauty And A Beat (Intro Clean)",
            "source_key": "Beauty And A Beat (Intro Clean).mp3|12345",
        }
        r = LOCAL.post("/api/ingest", json=payload)
        j = r.json()
        rows = local_db.list_tracks(local_app._conn)
        row = rows[0]
        report("/api/ingest 200 for matched payload", r.status_code == 200, r.text)
        report("/api/ingest keeps payload title with variant",
               j.get("title") == payload["title"] and row.get("title") == payload["title"],
               str({"response": j.get("title"), "row": row.get("title")}))
        report("/api/ingest keeps canonical title only in match",
               (row.get("match") or {}).get("matched_title") == "Beauty and a Beat", str(row.get("match")))
    finally:
        local_app._cloud_add = original_cloud_add


def test_ingest_source_key_prevents_commontrack_collapse():
    _reset_local_db("ingest_no_collapse")
    original_cloud_add = local_app._cloud_add
    try:
        local_app._cloud_add = lambda metadata: _canonical_match(
            title="Same Canonical", artist="Same Artist", cid=4242
        )
        base = {"artist": "Same Artist", "title": "Same Song"}
        r1 = LOCAL.post("/api/ingest", json={**base, "source_filename": "Same Song (Intro).mp3", "source_size": 101})
        r2 = LOCAL.post("/api/ingest", json={**base, "source_filename": "Same Song (Clean).mp3", "source_size": 202})
        rows = local_db.list_tracks(local_app._conn)
        paths = {r.get("file_path") for r in rows}
        report("/api/ingest accepts both same-commontrack source files",
               r1.status_code == 200 and r2.status_code == 200, f"{r1.status_code}, {r2.status_code}")
        report("/api/ingest does not collapse unique source files",
               len(rows) == 2 and len(paths) == 2, str(paths))
    finally:
        local_app._cloud_add = original_cloud_add


def test_native_drop_matches_dnd_paths_to_names():
    """Api.native_drop maps the dropped file NAMES (the tiny JS payload) to the
    real absolute paths the Cocoa layer captured in webview.dom._dnd_state['paths'],
    consuming matched entries, URL-decoding captured basenames, falling back to the
    captured paths when basenames don't line up, and emitting a user-facing status
    (no intake) when nothing was captured. The live pywebview drop EVENT can't be
    unit-tested; this pins the pure matching/dispatch contract behind it."""
    import webview.dom as _wd

    saved_paths = list(_wd._dnd_state.get("paths") or [])
    saved_ppp = local_app._process_dropped_paths

    def _recorder():
        import threading as _th
        done, box = _th.Event(), {}
        def _rec(paths, host, port, ui_queue):
            box.update(paths=list(paths), host=host, port=port)
            done.set()
        return _rec, done, box

    try:
        api = local_app.Api()
        api.configure("127.0.0.1", 8001, local_app.UIEventQueue())

        # 1) exact name match → intake spawned with paths in NAMES order; host/port
        #    threaded through; matched _dnd_state entries consumed.
        rec, done, box = _recorder()
        local_app._process_dropped_paths = rec
        _wd._dnd_state["paths"] = [("a.mp3", "/Music/a.mp3"), ("b.mp3", "/Music/b.mp3")]
        api.native_drop(["b.mp3", "a.mp3"])
        report("native_drop spawns intake on a name match", done.wait(2.0), "recorder never ran")
        report("native_drop maps names→captured paths in names order",
               box.get("paths") == ["/Music/b.mp3", "/Music/a.mp3"], str(box.get("paths")))
        report("native_drop threads configured host/port to the intake",
               box.get("host") == "127.0.0.1" and box.get("port") == 8001, str(box))
        report("native_drop consumes matched _dnd_state entries",
               _wd._dnd_state["paths"] == [], str(_wd._dnd_state["paths"]))

        # 2) subset of captured files dropped → only the matched entry is removed.
        rec, done, box = _recorder()
        local_app._process_dropped_paths = rec
        _wd._dnd_state["paths"] = [("a.mp3", "/Music/a.mp3"), ("b.mp3", "/Music/b.mp3")]
        api.native_drop(["b.mp3"])
        done.wait(2.0)
        report("native_drop matches only the dropped subset",
               box.get("paths") == ["/Music/b.mp3"], str(box.get("paths")))
        report("native_drop leaves unmatched _dnd_state entries intact",
               _wd._dnd_state["paths"] == [("a.mp3", "/Music/a.mp3")], str(_wd._dnd_state["paths"]))

        # 3) percent-encoded captured basename matches the decoded JS file name.
        rec, done, box = _recorder()
        local_app._process_dropped_paths = rec
        _wd._dnd_state["paths"] = [("a%20b.mp3", "/Music/a b.mp3")]
        api.native_drop(["a b.mp3"])
        done.wait(2.0)
        report("native_drop URL-decodes captured basenames before matching",
               box.get("paths") == ["/Music/a b.mp3"], str(box.get("paths")))

        # 4) names don't line up with captured basenames, but paths WERE captured →
        #    fall back to the captured paths rather than silently dropping intake.
        rec, done, box = _recorder()
        local_app._process_dropped_paths = rec
        _wd._dnd_state["paths"] = [("captured", "/Music/real.mp3")]
        api.native_drop(["does-not-line-up.mp3"])
        done.wait(2.0)
        report("native_drop falls back to captured paths when names mismatch",
               box.get("paths") == ["/Music/real.mp3"], str(box.get("paths")))
        report("native_drop clears _dnd_state after the fallback",
               _wd._dnd_state["paths"] == [], str(_wd._dnd_state["paths"]))

        # 5) nothing captured (e.g. browser/non-Cocoa) → NO intake; status emitted.
        rec, done, box = _recorder()
        local_app._process_dropped_paths = rec
        q = local_app.UIEventQueue()
        api.configure("127.0.0.1", 8001, q)
        _wd._dnd_state["paths"] = []
        api.native_drop(["x.mp3"])
        report("native_drop spawns NO intake when nothing was captured",
               not done.wait(0.25) and "paths" not in box, str(box))
        report("native_drop emits a '+ Add Tracks' status when empty",
               any(e.get("type") == "status" and "Add Tracks" in e.get("msg", "") for e in q.drain()),
               "no status event emitted")

        # 6) an Api that was never configured is a safe no-op (no intake, no crash).
        rec, done, box = _recorder()
        local_app._process_dropped_paths = rec
        _wd._dnd_state["paths"] = [("a.mp3", "/Music/a.mp3")]
        local_app.Api().native_drop(["a.mp3"])
        report("native_drop is a no-op until configured",
               not done.wait(0.25) and "paths" not in box, str(box))
    finally:
        local_app._process_dropped_paths = saved_ppp
        _wd._dnd_state["paths"] = saved_paths


def test_ui_adapter_file_path_and_native_drop_contracts():
    ui = (REPO / "prototypes" / "musicathon_mvp_ui.html").read_text()
    report("derivedRowToTrack hashes full file_path for row id",
           "function stableHash" in ui and "function rowKeyId" in ui and 'const id=fp?rowKeyId("fp_",fp)' in ui,
           "hashed file_path id contract missing")
    report("derivedRowToTrack exposes filePath for File Path column",
           "file_path:fp,filePath:fp" in ui, "filePath mapping missing")
    report("browser fallback parses Artist - Title filename and preserves variant title",
           "function parseFilename" in ui and 'const dash=base.indexOf(" - ")' in ui
           and "return{artist,title:title||base,remix,lookupTitle}" in ui
           and "title=meta.title||fallback.title" in ui,
           "filename fallback parse/display contract missing")
    report("pywebview drop handler bypasses /api/ingest fallback",
           "if(isDesktopFileIntakeMode()){showNativeDropWaitNotice();return}" in ui
           and "function showNativeDropWaitNotice" in ui
           and "No rows were created." in ui,
           "native drop bypass/fallback notice missing")
    report("desktop capability drops cannot call /api/ingest",
           "ingestDroppedFiles(e.dataTransfer.files,true)" not in ui
           and "if(caps.fileDialog){ingestDroppedFiles" not in ui,
           "desktop drop still has an ingest fallback branch")
    report("Cmd/Ctrl+A current-view select all remains wired",
           "selectAllVisible()" in ui and "visibleTrackIds()" in ui and "e.key.toLowerCase()===\"a\"" in ui,
           "select-all wiring missing")


def test_remove_endpoint():
    p = str(_tmp / "rm.sqlite")
    conn = local_db.connect(p)
    local_db.upsert(conn, "/x.mp3", {"artist": "A", "title": "T", "vibes": [],
                                     "lv_block": "[LV: ]"}, lv_written=False)
    report("remove deletes row", local_db.delete(conn, "/x.mp3") is True)
    report("remove is gone", local_db.get(conn, "/x.mp3") is None)
    report("remove missing returns False", local_db.delete(conn, "/nope.mp3") is False)


def test_local_charts_serves_fixtures():
    # Local /api/charts serves test_data/charts/ directly (no cloud needed).
    import os as _os
    _os.environ.pop("LYRICVIBE_CHARTS_DIR", None)  # use the real repo fixtures
    r = LOCAL.get("/api/charts")
    j = r.json()
    report("local /api/charts 200 with categories",
           r.status_code == 200 and len(j.get("categories", [])) > 0, str(j)[:120])


def test_settings_writeback_managed_flag():
    # managed=False writes raw tags (no [LV:] wrapper); managed=True (default)
    # writes the [LV:] block. Uses a temp mp3 so we don't touch repo files.
    import shutil
    import sys as _sys
    sys.path_insert = True
    _sys.path.insert(0, str(REPO / "src"))
    import metadata_writeback as wb
    src = REPO / "test_data" / "Warren G - Regulate (Clean) .mp3"
    if not src.exists():
        report("settings writeback (skipped, no fixture)", True)
        return
    raw = _tmp / "raw.mp3"
    managed = _tmp / "managed.mp3"
    shutil.copy(src, raw)
    shutil.copy(src, managed)
    r1 = wb.MetadataWriteback(managed=False).write(str(raw), "A | B")
    r2 = wb.MetadataWriteback(managed=True).write(str(managed), "A | B")
    raw_val = wb.MetadataWriteback().read_field(str(raw))
    managed_val = wb.MetadataWriteback().read_field(str(managed))
    report("managed=False writes raw tags (no [LV:])",
           bool(r1.success) and raw_val is not None and "[LV:" not in (raw_val or ""), str(raw_val))
    report("managed=True writes [LV:] block",
           bool(r2.success) and "[LV:" in (managed_val or ""), str(managed_val))


def test_retag_endpoint_writes_lv_block_and_preserves_file():
    """Re-tag is a LIVE writeback path (not just a toast): POST /api/retag must
    re-write the [LV:] block to the LOCAL file from the STORED DB vibes (no
    re-classify), returning lv_written=True, with the full block — ALL stored
    vibes — landing in the file's comment field and the file's existing tags
    (art + tag count) preserved. Also covers the 409 'no vibes to write' guard."""
    import shutil
    import sys as _sys
    _sys.path.insert(0, str(REPO / "src"))
    import metadata_writeback as wb
    src = REPO / "test_data" / "Warren G - Regulate (Clean) .mp3"
    if not src.exists():
        report("retag endpoint (skipped, no fixture)", True)
        return
    _reset_local_db("retag_endpoint")
    audio = _tmp / "retag.mp3"
    shutil.copy(src, audio)
    fp = str(audio)
    # 5 stored vibes (like the reported Despacito case).
    vibes = ["Radio", "Wedding", "Uplifting", "Dance", "Crowd Pleaser"]
    local_db.upsert(local_app._conn, fp, {
        "commontrack_id": 4242, "artist": "Luis", "title": "Despacito",
        "vibes": vibes, "lv_block": "[LV: ]",
    }, lv_written=False)
    row = local_db.get(local_app._conn, fp)
    report("row seeded with all 5 vibes", (row.get("vibes") or []) == vibes, str(row.get("vibes")))

    art_before = wb.MetadataWriteback().has_artwork(fp)
    keys_before = len(wb.MetadataWriteback().get_all_tag_keys(fp))

    r = LOCAL.post("/api/retag", json={"file_path": fp,
                "settings": {"writeOptions": {"includeLvPrefix": True}}})
    j = r.json()
    report("/api/retag 200", r.status_code == 200, r.text)
    report("/api/retag returns lv_written=True", j.get("lv_written") is True, str(j))

    field = wb.MetadataWriteback().read_field(fp)
    expected = "[LV: " + " | ".join(vibes) + "]"
    report("file comment contains the full [LV:] block with ALL 5 vibes",
           field is not None and expected in field, f"expected {expected!r} in {field!r}")
    report("album art preserved after retag",
           wb.MetadataWriteback().has_artwork(fp) == art_before)
    report("tag count not reduced after retag",
           len(wb.MetadataWriteback().get_all_tag_keys(fp)) >= keys_before)

    # 409 guard: a track with no vibes must not attempt a file write.
    nope = fp + "_novibes"
    local_db.upsert(local_app._conn, nope, {"vibes": [], "lv_block": "[LV: ]"})
    r2 = LOCAL.post("/api/retag", json={"file_path": nope})
    report("/api/retag 409 when no vibes to write", r2.status_code == 409, r2.text)


# ── A1: cloud /api/add accepts ISRC as a sole identity key ──────────────────
def test_cloud_add_accepts_isrc_only():
    """A1: a dropped file whose tags yield no artist/title but a valid ISRC
    must resolve via ISRC (or return a proper no-match) and never be rejected
    with HTTP 400 solely for missing artist+title.

    The 503 'key not configured' gate sits ABOVE the identity guard, so set a
    stub key and stub the resolver — this asserts the ISRC is forwarded to the
    resolve path with NO live Musixmatch calls (deterministic)."""
    original_key = cloud_app.API_KEY
    original_resolve = cloud_app._resolve_with_analysis
    seen = {}
    # Sentinel matched track returned by the stubbed resolver — proves the code
    # continued past the guard AND reached the resolve path with the ISRC.
    # analysis=None keeps it deterministic (no live classify), routing to the
    # production matched/no-analysis branch used for the has_lyrics=0 trap.
    sentinel_track = {
        "commontrack_id": 88001, "track_id": 88001,
        "artist_name": "ISRC Artist", "track_name": "ISRC Title",
        "track_isrc": "USUM71205367", "has_lyrics": 1, "track_rating": None,
    }

    def fake_resolve(artist, title, isrc=None):
        seen["artist"], seen["title"], seen["isrc"] = artist, title, isrc
        return sentinel_track, None, False

    try:
        cloud_app.API_KEY = "stub-key-for-test"
        cloud_app._resolve_with_analysis = fake_resolve

        # ISRC-only payload — artist and title intentionally absent.
        r = CLOUD.post("/api/add", json={"isrc": "USUM71205367"})
        j = r.json()

        report("/api/add isrc-only is NOT 400",
               r.status_code != 400, f"got {r.status_code} {r.text[:160]}")
        report("/api/add forwards ISRC to the resolver",
               seen.get("isrc") == "USUM71205367",
               f"resolver saw artist={seen.get('artist')!r} title={seen.get('title')!r} isrc={seen.get('isrc')!r}")
        report("/api/add isrc-only resolves (matched, no live call)",
               r.status_code == 200 and j.get("matched") is True,
               f"{r.status_code} {str(j)[:160]}")
    finally:
        cloud_app.API_KEY = original_key
        cloud_app._resolve_with_analysis = original_resolve


# ── D7: no-match echoes the attempted (normalized) query ──────────────────────
def test_cloud_add_no_match_echoes_attempted():
    """D7 (Pass 6 §3.x): a genuine /api/add no-match echoes the attempted
    (normalized) artist+title in ``match.attempted`` so the UI can show what was
    tried, and a commontrack_id direct lookup OMITS ``attempted``. The 503 key
    gate sits above the resolve path, so stub the key + resolver (no live calls).
    """
    original_key = cloud_app.API_KEY
    original_resolve = cloud_app._resolve_with_analysis
    try:
        cloud_app.API_KEY = "stub-key-for-test"
        cloud_app._resolve_with_analysis = lambda artist, title, isrc=None: (None, None, False)

        r = CLOUD.post("/api/add", json={"artist": "Daft Punk!!", "title": "One More Time (Remix)"})
        j = r.json()
        report("no-match returns matched=False", j.get("matched") is False, str(j)[:160])
        m = j.get("match") or {}
        report("no-match match.status is 'no_match'", m.get("status") == "no_match", str(m)[:160])
        att = m.get("attempted") or {}
        report("no-match echoes match.attempted", bool(att), str(m)[:200])
        report("attempted.normalized_title present", "normalized_title" in att, str(att)[:200])
        report("attempted.normalized_title is lowercased+punct-stripped",
               att.get("normalized_title") == "one more time remix", str(att))
        report("attempted.normalized_artist is lowercased+punct-stripped",
               att.get("normalized_artist") == "daft punk", str(att))
        report("_normalize_query helper strips punctuation + collapses whitespace",
               cloud_app._normalize_query("  Hello,  World!! ") == "hello world",
               cloud_app._normalize_query("  Hello,  World!! "))
    finally:
        cloud_app.API_KEY = original_key
        cloud_app._resolve_with_analysis = original_resolve

    # A commontrack_id direct (cache) lookup must OMIT attempted entirely.
    cid = 770011
    cloud_app.server_db.put(cloud_app._conn, {
        "commontrack_id": cid, "variant_kind": "original", "lyric_variant_kind": None,
        "isrc": None, "artist": "A", "title": "T", "track_rating": None,
        "explicit_level": "Clean", "faith": [], "vibes": [], "atomic_tags": [],
        "lv_block": "[LV: ]", "reasons": [], "rating_audience": None,
        "referenced_religions": []})
    r2 = CLOUD.post("/api/add", json={"commontrack_id": cid})
    j2 = r2.json()
    report("commontrack_id direct lookup is a cache hit (matched=True)",
           j2.get("matched") is True, str(j2)[:160])
    report("commontrack_id direct lookup omits match.attempted",
           "attempted" not in (j2.get("match") or {}), str(j2.get("match"))[:200])


def test_local_no_match_attempted_persists_to_library():
    """Issues 7 S10: a classify-only no-match row must preserve the cloud's
    match.attempted block through local_db → /api/library so Track Match can show
    the inferred/normalized artist-title tried for DJ-pool filenames."""
    _reset_local_db("i7_no_match_attempted")
    original_cloud_add = local_app._cloud_add
    attempted = {
        "artist": "Choka Choka", "title": "Choka Choka (MMP Intro Edit)",
        "normalized_artist": "choka choka", "normalized_title": "choka choka mmp intro edit",
    }
    try:
        local_app._cloud_add = lambda metadata: {
            "matched": False, "reason": "no_match",
            "query": {"artist": metadata.get("artist"), "title": metadata.get("title")},
            "match": {"status": "no_match", "attempted": attempted},
        }
        r = LOCAL.post("/api/ingest", json={"artist": "Choka Choka", "title": "Choka Choka (MMP Intro Edit)", "source_key": "choka-demo"})
        report("/api/ingest no-match 200", r.status_code == 200, r.text)
        lib = LOCAL.get("/api/library").json().get("tracks") or []
        m = (lib[0].get("match") if lib else {}) or {}
        report("/api/library preserves match.attempted for no-match row",
               m.get("attempted") == attempted, str(m))
    finally:
        local_app._cloud_add = original_cloud_add


# ── Pass 6 (C-DB): idempotent schema extensions ───────────────────────────────
def test_local_db_pass6_schema():
    """C-DB: the three new schema objects exist and are idempotent, and the new
    setter/getter functions round-trip. Asserts on a FRESH db."""
    p = str(_tmp / "pass6.sqlite")
    conn = local_db.connect(p)

    # (a) the three new objects exist
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    report("custom_vibes table exists", "custom_vibes" in tables, str(sorted(tables)))
    report("library_column_layouts table exists", "library_column_layouts" in tables, str(sorted(tables)))
    cols = [r[1] for r in conn.execute("PRAGMA table_info(library)").fetchall()]
    report("library.moods_json column exists", "moods_json" in cols, str(cols))
    report("library.themes_json column exists", "themes_json" in cols, str(cols))

    # (b) idempotency — connect() twice on the same file does not raise; schema stable
    local_db.connect(p)
    tables2 = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    report("connect() twice is idempotent (tables stable)", tables == tables2, str(sorted(tables2)))

    # (c) custom-vibe CRUD round-trip (create → list → update → list → delete → list)
    vid = local_db.upsert_custom_vibe(conn, {
        "name": "Sunset Drive", "icon": "sunset",
        "additive_tags": ["warm", "nostalgic"], "exclude_tags": ["aggressive"],
        "description": "golden-hour grooves", "enabled": True,
    })
    report("upsert_custom_vibe returns int id", isinstance(vid, int) and vid > 0, str(vid))
    listed = local_db.list_custom_vibes(conn)
    report("list_custom_vibes sees created vibe",
           len(listed) == 1 and listed[0]["name"] == "Sunset Drive", str(listed))
    report("list_custom_vibes decodes json arrays",
           listed[0]["additive_tags"] == ["warm", "nostalgic"] and listed[0]["exclude_tags"] == ["aggressive"],
           str(listed[0]))
    local_db.upsert_custom_vibe(conn, {
        "id": vid, "name": "Sunset Drive v2", "icon": "sunset2",
        "additive_tags": ["warm", "dreamy"], "exclude_tags": [], "enabled": False,
    })
    listed2 = local_db.list_custom_vibes(conn)
    report("upsert_custom_vibe updates by id (no dup)",
           len(listed2) == 1 and listed2[0]["name"] == "Sunset Drive v2", str(listed2))
    report("update reflects new additive_tags",
           listed2[0]["additive_tags"] == ["warm", "dreamy"], str(listed2[0]))
    report("delete_custom_vibe returns True", local_db.delete_custom_vibe(conn, vid) is True)
    report("list_custom_vibes empty after delete", local_db.list_custom_vibes(conn) == [])

    # (d) column-layout round-trip (set → get for library_all)
    local_db.set_column_layout(conn, "library_all",
                               visible=["title", "artist", "bpm"],
                               column_order=["artist", "title", "bpm"],
                               widths={"title": 260, "artist": 180})
    layout = local_db.get_column_layout(conn, "library_all")
    report("get_column_layout returns decoded dict incl widths",
           layout == {"visible": ["title", "artist", "bpm"], "column_order": ["artist", "title", "bpm"], "widths": {"title": 260, "artist": 180}},
           str(layout))
    report("get_column_layout missing → None", local_db.get_column_layout(conn, "nope") is None)

    # (e) upsert sets moods/themes then _row() reads them back as arrays
    fp = "/pass6/moods.mp3"
    local_db.upsert(conn, fp, {
        "commontrack_id": 42, "lyric_variant_kind": None, "artist": "A", "title": "T",
        "explicit_level": "Clean", "vibes": ["Radio"], "lv_block": "[LV: ]",
        "moods": ["euphoric", "energetic"], "themes": ["celebration"],
        "match": {"status": "matched_no_analysis", "confidence_band": "auto_accept", "has_lyrics": 1},
    }, lv_written=False)
    row = local_db.get(conn, fp)
    report("upsert→_row roundtrips moods as array", row["moods"] == ["euphoric", "energetic"], str(row.get("moods")))
    report("upsert→_row roundtrips themes as array", row["themes"] == ["celebration"], str(row.get("themes")))
    report("upsert→_row persists match.status for reloadable Track Match panels",
           row.get("match", {}).get("status") == "matched_no_analysis",
           str(row.get("match")))


# ── Pass 6 (C-WRITEBACK): /api/metadata shared writeback endpoint ─────────────
def test_metadata_endpoint():
    """C-WRITEBACK: POST /api/metadata writes the DB synchronously (DB-now) and
    returns a per-field pending status. rating → debounced file write (pending);
    moods/themes → DB-only (no pending). Missing track → 404."""
    _reset_local_db("metadata_ep")
    fp = "/meta/track.mp3"
    local_db.upsert(local_app._conn, fp,
                    _canonical_match(title="Meta", artist="M", cid=333), lv_written=False)
    # Deterministic queue: long debounce so no real file write fires mid-test.
    local_app._writeback_queue = local_app.WritebackQueue(
        local_app.wb.RatingWriter(), debounce_s=60)

    r = LOCAL.post("/api/metadata", json={"file_path": fp, "fields": {"rating": 4}})
    j = r.json()
    row = local_db.get(local_app._conn, fp)
    report("/api/metadata 200", r.status_code == 200, r.text)
    report("/api/metadata DB reflects rating=4 (DB-now)",
           (row or {}).get("rating") == 4, str((row or {}).get("rating")))
    report("/api/metadata returns rating pending",
           "rating" in (j.get("pending") or []), str(j.get("pending")))

    # DB-only field: moods persist, no file write pending.
    r2 = LOCAL.post("/api/metadata", json={"file_path": fp, "fields": {"moods": ["chill"]}})
    j2 = r2.json()
    row2 = local_db.get(local_app._conn, fp)
    report("/api/metadata moods DB-only persisted",
           (row2 or {}).get("moods") == ["chill"], str((row2 or {}).get("moods")))
    report("/api/metadata moods → no file pending",
           not (j2.get("pending")), str(j2.get("pending")))

    # track_id alias works the same as file_path.
    r3 = LOCAL.post("/api/metadata",
                    json={"track_id": fp, "fields": {"rating": 2}})
    row3 = local_db.get(local_app._conn, fp)
    report("/api/metadata accepts track_id alias",
           r3.status_code == 200 and (row3 or {}).get("rating") == 2, f"{r3.status_code} {r3.text}")

    # Missing track → 404 (never 500).
    r4 = LOCAL.post("/api/metadata", json={"file_path": "/nope.mp3", "fields": {"rating": 3}})
    report("/api/metadata missing track → 404", r4.status_code == 404, f"{r4.status_code} {r4.text}")


# ── A2: custom vibes persist via /api/vibes CRUD (local-app only) ──────────────
def test_custom_vibes_crud():
    """A2 (Pass 6 §6.x): custom vibes round-trip through the LOCAL DB via
    /api/vibes (GET/POST/PUT/DELETE), mapping the UI shape (tags/excludeTags,
    bool enabled) ↔ DB shape (additive_tags/exclude_tags, int enabled). This
    replaces the localStorage-only model that silently lost vibes on restart."""
    _reset_local_db("vibes_crud")

    # GET empty — the DB (not localStorage) is the source of truth.
    r0 = LOCAL.get("/api/vibes")
    report("GET /api/vibes 200", r0.status_code == 200, r0.text)
    report("GET /api/vibes empty list", r0.json().get("vibes") == [], str(r0.json()))

    # POST one (UI shape, no id) → vibe echoed back WITH the DB int id.
    created = LOCAL.post("/api/vibes", json={
        "name": "Sunset Drive", "icon": "sunset",
        "tags": ["warm", "nostalgic"], "excludeTags": ["aggressive"],
        "description": "golden-hour grooves", "enabled": True,
    })
    j = created.json()
    report("POST /api/vibes 200", created.status_code == 200, created.text)
    vibe = j.get("vibe") or {}
    report("POST /api/vibes returns db int id", isinstance(vibe.get("id"), int) and vibe["id"] > 0, str(vibe))
    report("POST /api/vibes exposes tags (not additive_tags)",
           "tags" in vibe and "additive_tags" not in vibe, str(vibe))
    report("POST /api/vibes exposes excludeTags (not exclude_tags)",
           "excludeTags" in vibe and "exclude_tags" not in vibe, str(vibe))
    report("POST /api/vibes enabled is a real bool", vibe.get("enabled") is True, str(vibe.get("enabled")))
    vid = vibe.get("id")

    # GET has it, remapped to the UI shape.
    g_vibes = LOCAL.get("/api/vibes").json().get("vibes") or []
    report("GET /api/vibes has created vibe",
           len(g_vibes) == 1 and g_vibes[0].get("id") == vid, str(g_vibes))
    row = g_vibes[0] if g_vibes else {}
    report("GET maps additive_tags→tags", row.get("tags") == ["warm", "nostalgic"], str(row))
    report("GET maps exclude_tags→excludeTags", row.get("excludeTags") == ["aggressive"], str(row))

    # PUT (rename + tag change + disable) by id → upsert, no duplicate row.
    pu = LOCAL.put("/api/vibes", json={
        "id": vid, "name": "Dusk Drive", "icon": "sunset",
        "tags": ["warm", "dreamy"], "excludeTags": [], "enabled": False,
    })
    report("PUT /api/vibes 200", pu.status_code == 200, pu.text)
    g2 = LOCAL.get("/api/vibes").json().get("vibes") or []
    g2v = g2[0] if g2 else {}
    report("PUT upserts by id (no duplicate)", len(g2) == 1, str(g2))
    report("PUT reflects rename", g2v.get("name") == "Dusk Drive", str(g2v))
    report("PUT reflects tags change", g2v.get("tags") == ["warm", "dreamy"], str(g2v))
    report("PUT reflects enabled=False bool", g2v.get("enabled") is False, str(g2v))
    missing = LOCAL.put("/api/vibes", json={
        "id": 999999, "name": "Missing", "icon": "x",
        "tags": [], "excludeTags": [], "enabled": True,
    })
    report("PUT /api/vibes unknown id → 404 (no accidental create)",
           missing.status_code == 404, f"{missing.status_code} {missing.text}")

    # DELETE by id → gone.
    d = LOCAL.delete("/api/vibes", params={"id": vid})
    report("DELETE /api/vibes 200 ok=True", d.status_code == 200 and d.json().get("ok") is True, d.text)
    report("GET /api/vibes empty after delete", LOCAL.get("/api/vibes").json().get("vibes") == [])
    report("DELETE missing id → ok=False (no raise)",
           LOCAL.delete("/api/vibes", params={"id": vid}).json().get("ok") is False)


# ── C3: local-only /api/logs (sanitized tail) + cloud-negative guard ───────────
def test_logs_endpoint_sanitized_and_local_only():
    """C3 (Pass 6 §Logging + Troubleshoot): ``GET /api/logs?tail=N`` is a
    LOCAL-APP-ONLY endpoint returning ``{lines, path}`` where each line is
    sanitized — API keys / tokens / bearer / long hex|base64 tokens are masked
    and home-directory usernames are redacted. The cloud proxy must NOT expose
    this (or any log) route (P0 security)."""
    # Write a known-sensitive line through the configured logger so it lands in
    # the real rotating file the endpoint reads from.
    sensitive = ("classify failed key=SECRET123 token=abc123def456 bearer XYZ789 "
                 "Authorization: Bearer deadbeefcafebabe1234567890abcdef12345678 "
                 "path=/Users/bob/Music/track.mp3")
    local_app.logger.warning(sensitive)
    for h in local_app.logger.handlers:
        try:
            h.flush()
        except Exception:
            pass

    r = LOCAL.get("/api/logs", params={"tail": 200})
    report("/api/logs 200", r.status_code == 200, r.text)
    j = r.json()
    report("/api/logs returns {lines, path} shape",
           isinstance(j.get("lines"), list) and isinstance(j.get("path"), str),
           str({k: j.get(k) for k in ("lines", "path")})[:200])
    report("/api/logs path is display-only, not the raw filesystem path",
           j.get("path") != str(local_app.LOG_PATH) and str(local_app.LOG_PATH.parent) not in (j.get("path") or ""),
           str({"returned": j.get("path"), "raw": str(local_app.LOG_PATH)})[:240])
    report("/api/logs display path still names the standard log location",
           "~/.lyricvibe/logs/" in (j.get("path") or "") and "lyricvibe.log" in (j.get("path") or ""),
           str(j.get("path")))

    blob = "\n".join(j.get("lines") or [])

    # (a) secrets redacted — none of the raw secret values survive.
    report("/api/logs redacts API key value SECRET123",
           "SECRET123" not in blob, blob[:240])
    report("/api/logs redacts token value abc123def456",
           "abc123def456" not in blob, blob[:240])
    report("/api/logs redacts bearer value XYZ789",
           "XYZ789" not in blob, blob[:240])
    report("/api/logs redacts long Authorization token",
           "deadbeefcafebabe" not in blob, blob[:240])

    # (b-home) JSON-quoted secret form must also redact (F4 hardening).
    json_blob = ""
    try:
        local_app.logger.info('cfg {"api_key":"JSONSECRET99","token":"JSONTOK99"}')
        json_blob = str(LOCAL.get("/api/logs", params={"tail": 50}).json())
    except Exception:
        pass
    report("/api/logs redacts JSON-quoted api_key value JSONSECRET99",
           "JSONSECRET99" not in json_blob, json_blob[:240])
    report("/api/logs redacts JSON-quoted token value JSONTOK99",
           "JSONTOK99" not in json_blob, json_blob[:240])

    # (b) home-directory username redacted to the masked form (not leaked).
    report("/api/logs redacts /Users/<name> → /Users/<redacted>",
           "Users/<redacted>" in blob, blob[:240])
    report("/api/logs does not leak /Users/bob",
           "/Users/bob" not in blob, blob[:240])

    # tail cap is honored (no more than requested lines returned).
    report("/api/logs honors tail cap", len(j.get("lines") or []) <= 200,
           str(len(j.get("lines") or [])))

    # Local-only log-folder reveal is server-side: UI never needs the raw path.
    local_paths = {getattr(rt, "path", "") for rt in local_app.app.routes}
    report("local app exposes server-side /api/reveal-log-folder endpoint",
           "/api/reveal-log-folder" in local_paths, sorted(p for p in local_paths if "log" in p.lower()))

    # P0 SECURITY: the cloud proxy must never expose a log route.
    cloud_paths = {getattr(rt, "path", "") for rt in cloud_app.app.routes}
    log_routes = sorted(p for p in cloud_paths if "log" in p.lower())
    report("cloud app has NO /api/logs route (P0)", "/api/logs" not in cloud_paths,
           f"log-shaped routes on cloud: {log_routes}")


# ── E1: per-profile column layouts round-trip via /api/columns (local-app only) ──
def test_columns_endpoint_roundtrip():
    """E1 (Pass 6 §3.x Column settings per view type): GET/POST /api/columns
    round-trip a per-profile layout. POST persists via local_db.set_column_layout;
    GET returns {visible, order} for a saved profile and null for an unknown /
    unset profile so the UI can fall back to its per-profile defaults."""
    _reset_local_db("columns_rt")
    prof = "library_all"

    # Unset profile → null (UI falls back to defaults, not a 500/404).
    r0 = LOCAL.get("/api/columns", params={"profile": prof})
    report("GET /api/columns unset profile → 200 null",
           r0.status_code == 200 and r0.json() is None, f"{r0.status_code} {r0.text}")

    # POST a layout (visible + order + widths).
    r1 = LOCAL.post("/api/columns", json={
        "profile": prof,
        "visible": ["title", "artist", "bpm"],
        "order": ["artist", "title", "bpm"],
        "widths": {"title": 260, "artist": 180},
    })
    report("POST /api/columns 200", r1.status_code == 200, r1.text)

    # GET returns the saved layout, mapped to {visible, order}.
    r2 = LOCAL.get("/api/columns", params={"profile": prof})
    j2 = r2.json()
    report("GET /api/columns returns saved {visible, order, widths}",
           j2 == {"visible": ["title", "artist", "bpm"], "order": ["artist", "title", "bpm"], "widths": {"title": 260, "artist": 180}},
           str(j2))

    # A different, never-set profile → null (independence per profile).
    r3 = LOCAL.get("/api/columns", params={"profile": "vibe_views"})
    report("GET /api/columns other unset profile → null",
           r3.status_code == 200 and r3.json() is None, f"{r3.status_code} {r3.text}")

    # POST upserts (second POST replaces, not appends).
    LOCAL.post("/api/columns", json={
        "profile": prof, "visible": ["title"], "order": ["title"], "widths": {"title": 300},
    })
    r4 = LOCAL.get("/api/columns", params={"profile": prof})
    report("POST /api/columns upserts (replace, not dup)",
           r4.json() == {"visible": ["title"], "order": ["title"], "widths": {"title": 300}}, str(r4.json()))


# ── E3: cloud derived builder includes moods/themes label arrays ────────────────
def test_i7_chart_config_and_sidebar_order_endpoints():
    """Issues 7 S3/S4/S5: chart config and sidebar chart/vibe order are
    local DB-backed preferences. Chart config defaults from available fixture
    sections, POST persists enabled chart IDs/order per section, and generic
    sidebar-order stores both chart and vibe display order."""
    _reset_local_db("i7_chart_sidebar")

    r0 = LOCAL.get("/api/chart-config")
    report("GET /api/chart-config 200", r0.status_code == 200, r0.text[:200])
    j0 = r0.json()
    sections = j0.get("sections") or []
    available = j0.get("available") or {}
    report("GET /api/chart-config returns sections", isinstance(sections, list) and len(sections) >= 1, str(j0)[:240])
    report("GET /api/chart-config returns available by section", isinstance(available, dict) and all(s.get("id") in available for s in sections), str(available)[:240])

    # Pick a section with at least two charts when possible so order reversal is meaningful.
    sec = next((s for s in sections if len(s.get("charts") or []) >= 2), sections[0] if sections else {"id": "apple", "charts": []})
    sid = sec.get("id")
    original = list(sec.get("charts") or [])
    new_order = list(reversed(original[:2])) if len(original) >= 2 else original
    r1 = LOCAL.post("/api/chart-config", json={"sections": [{"id": sid, "charts": new_order}]})
    report("POST /api/chart-config 200", r1.status_code == 200, r1.text)
    r2 = LOCAL.get("/api/chart-config")
    sec2 = next((s for s in (r2.json().get("sections") or []) if s.get("id") == sid), {})
    report("GET /api/chart-config returns persisted chart order/subset",
           sec2.get("charts") == new_order, str(sec2))

    # Sidebar order is generic and local-only: one endpoint, explicit kind.
    vibes_order = ["Wedding", "Radio", "Custom Clean"]
    charts_order = new_order or ["chart_a", "chart_b"]
    rv = LOCAL.post("/api/sidebar-order", json={"kind": "vibes", "order": vibes_order})
    rc = LOCAL.post("/api/sidebar-order", json={"kind": "charts", "order": charts_order})
    report("POST /api/sidebar-order vibes 200", rv.status_code == 200, rv.text)
    report("POST /api/sidebar-order charts 200", rc.status_code == 200, rc.text)
    gv = LOCAL.get("/api/sidebar-order", params={"kind": "vibes"})
    gc = LOCAL.get("/api/sidebar-order", params={"kind": "charts"})
    report("GET /api/sidebar-order vibes returns persisted order",
           gv.json() == {"kind": "vibes", "order": vibes_order}, str(gv.json()))
    report("GET /api/sidebar-order charts returns persisted order",
           gc.json() == {"kind": "charts", "order": charts_order}, str(gc.json()))
    bad = LOCAL.post("/api/sidebar-order", json={"kind": "bad", "order": []})
    report("POST /api/sidebar-order invalid kind → 400", bad.status_code == 400, f"{bad.status_code} {bad.text}")


# ── E3: cloud derived builder includes moods/themes label arrays ────────────────
def test_cloud_derived_includes_moods_themes():
    """E3 (Pass 6 §Mood & Theme + §10.x): cloud_app._derived_from_classification
    places moods (from analysis.moods.main_moods) and themes (from
    analysis.themes.main_themes labels — lyric quotes dropped) into derived, so
    local_db.upsert persists them via the C-DB moods_json/themes_json columns.
    Uses a real (minimal) analysis so the real classify() runs — no stub."""
    track = {"commontrack_id": 9001, "track_id": 9001, "artist_name": "Mood Artist",
             "track_name": "Mood Track", "track_isrc": None, "has_lyrics": 1,
             "track_rating": None}
    analysis = {
        "rating": {"audience": "PG"},
        "moderation": {"needs_moderation": False, "categories": []},
        "moods": {"main_moods": ["love", "heartbreak"], "description": "PROSE TO DROP"},
        "themes": {"main_themes": [
            {"theme": "celebration", "quotes": ["LYRIC SNIPPET ONE"]},
            {"theme": "nightlife", "quotes": ["LYRIC SNIPPET TWO"]},
        ], "description": "PROSE TO DROP"},
    }
    derived = cloud_app._derived_from_classification(track, analysis, None)
    flat = json.dumps(derived)
    report("derived includes moods labels from analysis.moods.main_moods",
           derived.get("moods") == ["love", "heartbreak"], str(derived.get("moods")))
    report("derived includes theme labels from analysis.themes.main_themes",
           derived.get("themes") == ["celebration", "nightlife"], str(derived.get("themes")))
    report("derived drops theme lyric quotes", "LYRIC SNIPPET" not in flat, flat[:160])
    # No-analysis branch yields empty arrays (still present so upsert stores []).
    derived_na = cloud_app._derived_from_classification(track, None, None)
    report("derived no-analysis → moods []", derived_na.get("moods") == [], str(derived_na.get("moods")))
    report("derived no-analysis → themes []", derived_na.get("themes") == [], str(derived_na.get("themes")))


# ── E3: /api/add persists moods/themes label arrays to the local DB ────────────
def test_add_persists_moods_themes():
    """E3: a local /api/add (stubbed matcher returning derived WITH moods/themes)
    surfaces the label arrays in the response AND persists them to the local DB
    (read back via local_db.get). DB-only — not routed through file writeback."""
    _reset_local_db("add_moods")
    audio = _tmp / "Mood Track.mp3"
    audio.write_bytes(b"stub audio for moods/themes add")
    original_cloud_add = local_app._cloud_add
    original_read_tags = local_app._read_tags
    try:
        local_app._cloud_add = lambda metadata: {
            **_canonical_match(title="Mood Track", artist="Mood Artist", cid=555),
            "moods": ["euphoric", "energetic"],
            "themes": ["celebration", "love"],
        }
        local_app._read_tags = lambda fp: {
            "tags": {"artist": "Mood Artist", "title": "Mood Track"},
            "filename": audio.name,
            "audio": {"duration_s": 100.0, "container": "mp3",
                      "bitrate": 320000, "sample_rate": 44100},
            "size_bytes": audio.stat().st_size,
        }
        r = LOCAL.post("/api/add", json={"file_path": str(audio), "writeback": False})
        j = r.json()
        row = local_db.get(local_app._conn, str(audio))
        report("/api/add 200 for moods/themes fixture", r.status_code == 200, r.text)
        report("/api/add response exposes moods",
               j.get("moods") == ["euphoric", "energetic"], str(j.get("moods")))
        report("/api/add response exposes themes",
               j.get("themes") == ["celebration", "love"], str(j.get("themes")))
        report("moods persisted to library.moods_json",
               row["moods"] == ["euphoric", "energetic"], str(row.get("moods")))
        report("themes persisted to library.themes_json",
               row["themes"] == ["celebration", "love"], str(row.get("themes")))
    finally:
        local_app._cloud_add = original_cloud_add
        local_app._read_tags = original_read_tags


# ── TG-LOCAL-1 (I2-27): valid local file persists on /api/add even on a cloud no-match ─
def test_add_persists_valid_file_on_cloud_no_match():
    """TG-LOCAL-1 (I2-27): a valid local file is the source of truth, so /api/add
    must upsert + persist it to the Local DB even when the cloud classify-proxy
    returns matched=False / reason=no_match. The cloud match is derived-only; a
    no-match must never drop the user's file from their library."""
    _reset_local_db("add_no_match_persist")
    audio = _tmp / "Unknown Pressing - White Label Mix.mp3"
    audio.write_bytes(b"stub audio for no-match persistence")
    original_cloud_add = local_app._cloud_add
    original_read_tags = local_app._read_tags
    try:
        # Genuine cloud no-match (mirrors cloud_app /api/add no_match shape).
        local_app._cloud_add = lambda metadata: {
            "matched": False,
            "reason": "no_match",
            "query": {"artist": metadata.get("artist"), "title": metadata.get("title")},
            "match": {"status": "no_match",
                      "attempted": {"artist": metadata.get("artist"),
                                    "title": metadata.get("title")}},
        }
        local_app._read_tags = lambda fp: {
            "tags": {"artist": "Unknown Pressing", "title": "White Label Mix"},
            "filename": audio.name,
            "audio": {"duration_s": 360.0, "container": "mp3",
                      "bitrate": 320000, "sample_rate": 44100},
            "size_bytes": audio.stat().st_size,
        }
        r = LOCAL.post("/api/add", json={"file_path": str(audio), "writeback": False})
        j = r.json()
        row = local_db.get(local_app._conn, str(audio))
        report("/api/add returns 200 on cloud no-match", r.status_code == 200, r.text)
        report("/api/add response carries matched=False",
               j.get("matched") is False, str(j.get("matched")))
        report("/api/add persisted the no-match file to the local DB (get)",
               row is not None and row.get("file_path") == str(audio),
               str(row.get("file_path") if row else None))
        report("/api/add persisted file identity (artist/title) on no-match",
               row is not None and row.get("artist") == "Unknown Pressing"
               and row.get("title") == "White Label Mix",
               str({"artist": row.get("artist"), "title": row.get("title")} if row else None))
        report("/api/add preserved the no_match match block in the row",
               (row.get("match") or {}).get("status") == "no_match",
               str(row.get("match")))
        # And it must surface through the public library endpoint (not just get()).
        lib = LOCAL.get("/api/library").json().get("tracks") or []
        paths = [t.get("file_path") for t in lib]
        report("/api/library surfaces the no-match file", str(audio) in paths, str(paths))
    finally:
        local_app._cloud_add = original_cloud_add
        local_app._read_tags = original_read_tags


# ── F4: matched_no_analysis surfaces track_rating + identity (Pass 6 §3.x) ───────
def test_cloud_add_matched_no_analysis_surfaces_fields():
    """F4 (Pass 6 §3.x — ISRC-but-no-lyrics): a track matched by ISRC with no
    analysis (status=matched_no_analysis) surfaces the available fields —
    identity (matched_title/matched_artist/isrc/commontrack_id) + popularity
    (track_rating, Musixmatch 1–100) — in the response so the UI's Track Match
    panel can distinguish it from no_match and show WHY there are no lyrics.
    Stubs the resolver like the A1 test (no live Musixmatch calls)."""
    original_key = cloud_app.API_KEY
    original_resolve = cloud_app._resolve_with_analysis
    try:
        cloud_app.API_KEY = "stub-key-for-test"
        # ISRC-resolved track with has_lyrics=0 and NO analysis → routes to the
        # matched_no_analysis branch. track_rating=72 is the Musixmatch popularity.
        sentinel_track = {
            "commontrack_id": 88002, "track_id": 88002,
            "artist_name": "ISRC Artist", "track_name": "ISRC Title",
            "track_isrc": "USUM71205367", "has_lyrics": 0, "track_rating": 72,
        }
        cloud_app._resolve_with_analysis = lambda artist, title, isrc=None: (sentinel_track, None, False)

        r = CLOUD.post("/api/add", json={"isrc": "USUM71205367"})
        j = r.json()
        report("matched_no_analysis: /api/add 200", r.status_code == 200, r.text[:160])
        report("matched_no_analysis: matched True (identity resolved)",
               j.get("matched") is True, str(j)[:160])
        report("matched_no_analysis: distinct status (not matched)",
               j.get("status") == "matched_no_analysis", str(j.get("status")))
        # Available fields surfaced at top level (from derived).
        report("matched_no_analysis: top-level track_rating (popularity) surfaced",
               j.get("track_rating") == 72, str(j.get("track_rating")))
        report("matched_no_analysis: top-level identity (isrc) surfaced",
               j.get("isrc") == "USUM71205367", str(j.get("isrc")))
        report("matched_no_analysis: top-level identity (commontrack_id) surfaced",
               j.get("commontrack_id") == 88002, str(j.get("commontrack_id")))
        # The match block also surfaces identity + popularity (the available-field
        # set the Track Match panel renders for the needs-analysis branch).
        m = j.get("match") or {}
        report("matched_no_analysis: match surfaces track_rating (popularity)",
               m.get("track_rating") == 72, str(m)[:200])
        report("matched_no_analysis: match surfaces identity isrc",
               m.get("isrc") == "USUM71205367", str(m)[:200])
        report("matched_no_analysis: match surfaces identity matched_title",
               m.get("matched_title") == "ISRC Title", str(m)[:200])
        report("matched_no_analysis: status mirrored into match block",
               m.get("status") == "matched_no_analysis", str(m)[:200])
    finally:
        cloud_app.API_KEY = original_key
        cloud_app._resolve_with_analysis = original_resolve


# ── #16: Clean/Super-Clean DJ-pool variant forces explicit_level='Clean' ────────
def test_cloud_add_clean_pool_override():
    """#16 (Stream A): a DJ-pool Clean / Super Clean file is clean by construction
    (the pool muted the words), so /api/add forces the derived explicit_level to
    'Clean' even when the matched ORIGINAL recording's analysis is Explicit. Stubs
    the resolver (no live Musixmatch calls) and exercises the real add() →
    _derived_from_classification(file_clean_pool=True) override path."""
    original_key = cloud_app.API_KEY
    original_resolve = cloud_app._resolve_with_analysis
    try:
        cloud_app.API_KEY = "stub-key-for-test"
        # An Explicit analysis (rating R) that would normally yield 'Explicit'.
        explicit_analysis = {"rating": {"audience": "R"},
                             "moderation": {"needs_moderation": False, "categories": []}}
        sentinel_track = {
            "commontrack_id": 99016, "track_id": 99016,
            "artist_name": "Pool Artist", "track_name": "Pool Song (Clean)",
            "track_isrc": "X", "has_lyrics": 1, "track_rating": 60,
        }
        cloud_app._resolve_with_analysis = lambda artist, title, isrc=None: (
            sentinel_track, explicit_analysis, False)

        # Clean-pool file: the TITLE carries '(Clean)' → cloud detects it.
        r = CLOUD.post("/api/add", json={"artist": "Pool Artist",
                                        "title": "Pool Song (Clean)"})
        j = r.json()
        report("#16 clean-pool: /api/add 200", r.status_code == 200, r.text[:160])
        report("#16 clean-pool: explicit_level forced to 'Clean' (from R-rated analysis)",
               j.get("explicit_level") == "Clean", str(j.get("explicit_level")))
        report("#16 clean-pool: 'clean_pool_override' reason recorded",
               "clean_pool_override" in (j.get("reasons") or []), str(j.get("reasons")))
        report("#16 clean-pool: caches under the 'clean' variant (distinct from explicit)",
               j.get("variant_kind") == "clean", str(j.get("variant_kind")))

        # Super-clean detected from the title alone (local_app misses super-clean).
        sentinel_track2 = dict(sentinel_track, commontrack_id=99017, track_id=99017,
                               track_name="Pool Song (Super Clean)")
        cloud_app._resolve_with_analysis = lambda artist, title, isrc=None: (
            sentinel_track2, explicit_analysis, False)
        r2 = CLOUD.post("/api/add", json={"artist": "Pool Artist",
                                         "title": "Pool Song (Super Clean)"})
        j2 = r2.json()
        report("#16 super-clean: explicit_level forced to 'Clean' (title-detected)",
               j2.get("explicit_level") == "Clean", str(j2.get("explicit_level")))

        # A NON-clean file keeps its true explicit level (no false override).
        sentinel_track3 = dict(sentinel_track, commontrack_id=99018, track_id=99018,
                               track_name="Pool Song")
        cloud_app._resolve_with_analysis = lambda artist, title, isrc=None: (
            sentinel_track3, explicit_analysis, False)
        r3 = CLOUD.post("/api/add", json={"artist": "Pool Artist",
                                         "title": "Pool Song"})
        j3 = r3.json()
        report("#16 non-clean: explicit_level NOT overridden (stays Explicit)",
               j3.get("explicit_level") == "Explicit", str(j3.get("explicit_level")))
    finally:
        cloud_app.API_KEY = original_key
        cloud_app._resolve_with_analysis = original_resolve


# ── S14 (Issues 7): cloud /api/add thread-safety under shared-connection access ──
def _blocks_on_lock(lock, read_fn):
    """True iff read_fn cannot complete while lock is held by another thread."""
    import threading
    import time
    lock_held = threading.Event()
    release = threading.Event()

    def hold():
        with lock:
            lock_held.set()
            release.wait(timeout=5)

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    lock_held.wait(timeout=5)

    done = threading.Event()
    box = {}

    def run():
        try:
            read_fn()
        except Exception as e:
            box["err"] = repr(e)
        finally:
            done.set()

    reader = threading.Thread(target=run, daemon=True)
    reader.start()
    time.sleep(0.10)
    blocked = not done.is_set()
    release.set()
    reader.join(timeout=5)
    holder.join(timeout=5)
    return blocked, box.get("err")


def test_cloud_add_cache_concurrent_thread_safe():
    """Issues 7 S14 regression: cloud_app uses one module-level sqlite3
    FastAPI worker threads (connect(check_same_thread=False)). sqlite3
    connections are NOT safe for concurrent use — overlapping execute() calls
    on one connection from multiple threads raise sqlite3.InterfaceError (the
    reported /api/add crash). check_same_thread=False only disables the
    thread-identity check; it adds NO serialization. The module's _LOCK must
    therefore serialize ALL connection access, reads included.

    Three angles, in order of how hard each locks the invariant:
      (A) Deterministic invariant — server_db.get / list_tracks must acquire
          _LOCK. We hold _LOCK from a worker and assert a concurrent read
          CANNOT finish while the lock is held. This is the guaranteed red on
          unfixed code, which leaves reads unlocked. (Exact reproduction of
          sqlite3.InterfaceError via a threadpool is timing-dependent, so the
          concrete unsafe invariant — 'a read does not serialize on _LOCK' —
          is what is locked deterministically here.)
      (B) Cloud-app shape — N threads call cloud_app.add(commontrack_id=...)
          on the shared cloud_app._conn cache-hit path (no network). Must not
          raise and must return deterministic matched/cached responses.
      (C) Lower-level shared connection — N threads do get + increment_served
          on one connection; must not raise and must not lose updates.
    """
    import threading
    import time
    import server_db

    LOCK = server_db._LOCK

    # ── (A) deterministic invariant: reads must serialize on _LOCK ──────────
    blocked_get, err_get = _blocks_on_lock(LOCK,
        lambda: server_db.get(cloud_app._conn, 47001, None))
    report("S14 (A) server_db.get serializes on _LOCK (blocks while lock held)",
           blocked_get and not err_get,
           err_get or "get did not block on _LOCK (shared read is un-serialized)")
    blocked_list, err_list = _blocks_on_lock(LOCK,
        lambda: server_db.list_tracks(cloud_app._conn))
    report("S14 (A) server_db.list_tracks serializes on _LOCK (blocks while lock held)",
           blocked_list and not err_list,
           err_list or "list_tracks did not block on _LOCK (shared read is un-serialized)")

    # ── (B) cloud-app shape: concurrent /api/add cache hits on the shared conn
    cid = 47001
    server_db.put(cloud_app._conn, {
        "commontrack_id": cid, "variant_kind": "original", "lyric_variant_kind": None,
        "isrc": None, "artist": "Conc Artist", "title": "Conc Title", "track_rating": None,
        "explicit_level": "Clean", "faith": [], "vibes": [], "atomic_tags": [],
        "lv_block": "[LV: ]", "reasons": [], "rating_audience": None,
        "referenced_religions": []})

    NB = 12
    errs_b = []
    resps_b = []
    barrier_b = threading.Barrier(NB)

    def worker_b():
        try:
            barrier_b.wait()
            r = cloud_app.add(cloud_app.AddRequest(commontrack_id=cid))
            resps_b.append(r)
        except Exception as e:
            errs_b.append(repr(e))

    threads_b = [threading.Thread(target=worker_b, daemon=True) for _ in range(NB)]
    for t in threads_b:
        t.start()
    for t in threads_b:
        t.join(timeout=30)

    report("S14 (B) concurrent /api/add cache hits: no sqlite3.InterfaceError",
           not errs_b, "; ".join(errs_b[:3]) or "no error")
    report("S14 (B) concurrent /api/add cache hits: all responses matched=True",
           len(resps_b) == NB and all(r.get("matched") is True for r in resps_b),
           f"{len(resps_b)}/{NB} matched")
    report("S14 (B) concurrent /api/add cache hits: deterministic cached=True",
           len(resps_b) == NB and all(r.get("cached") is True for r in resps_b),
           f"{len([r for r in resps_b if r.get('cached') is True])}/{NB} cached")
    report("S14 (B) concurrent /api/add cache hits: deterministic commontrack_id echoed",
           len(resps_b) == NB and all(r.get("commontrack_id") == cid for r in resps_b),
           "cid mismatch")

    # ── (C) lower-level shared connection: get + increment_served, no lost updates
    conn_c = server_db.connect(str(_tmp / "s14_shared.sqlite"))
    cid_c = 48001
    server_db.put(conn_c, {
        "commontrack_id": cid_c, "variant_kind": "original", "lyric_variant_kind": None,
        "isrc": None, "artist": "C", "title": "C", "track_rating": None,
        "explicit_level": "Clean", "faith": [], "vibes": [], "atomic_tags": [],
        "lv_block": "[LV: ]", "reasons": [], "rating_audience": None,
        "referenced_religions": []})

    NC = 12
    ITERS = 25
    errs_c = []
    barrier_c = threading.Barrier(NC)

    def worker_c():
        try:
            barrier_c.wait()
            for _ in range(ITERS):
                server_db.get(conn_c, cid_c, None)
                server_db.increment_served(conn_c, cid_c, None)
        except Exception as e:
            errs_c.append(repr(e))

    threads_c = [threading.Thread(target=worker_c, daemon=True) for _ in range(NC)]
    for t in threads_c:
        t.start()
    for t in threads_c:
        t.join(timeout=30)

    final_c = server_db.get(conn_c, cid_c, None)
    expected_served = 1 + NC * ITERS  # put() seeds times_served=1; each increment adds 1
    report("S14 (C) shared-conn concurrent get/increment_served: no InterfaceError",
           not errs_c, "; ".join(errs_c[:3]) or "no error")
    report("S14 (C) shared-conn concurrent get/increment_served: no lost updates",
           bool(final_c) and final_c["times_served"] == expected_served,
           f"times_served={final_c['times_served'] if final_c else None} expected={expected_served}")


def test_local_db_reads_serialize_on_lock():
    """Review P1: local_app also uses one check_same_thread=False sqlite
    connection across FastAPI threadpool workers. All local_db reads must acquire
    local_db._LOCK just like writes, otherwise concurrent /api/add + /api/library
    can reproduce the same sqlite InterfaceError class fixed for cloud S14."""
    conn = _reset_local_db("local_read_lock")
    fp = "/local/lock.mp3"
    local_db.upsert(conn, fp, _canonical_match(title="Lock", artist="Local", cid=90001), lv_written=False)
    vid = local_db.upsert_custom_vibe(conn, {"name": "Lock Vibe", "additive_tags": ["language_clean"], "exclude_tags": []})
    local_db.set_column_layout(conn, "library_all", ["title"], ["title"], {"title": 240})
    local_db.set_ui_config(conn, "sidebar_order:vibes", {"order": ["Lock Vibe"]})

    checks = [
        ("local_db.get", lambda: local_db.get(conn, fp)),
        ("local_db.list_tracks", lambda: local_db.list_tracks(conn)),
        ("local_db.list_custom_vibes", lambda: local_db.list_custom_vibes(conn)),
        ("local_db.get_column_layout", lambda: local_db.get_column_layout(conn, "library_all")),
        ("local_db.get_ui_config", lambda: local_db.get_ui_config(conn, "sidebar_order:vibes")),
    ]
    for name, fn in checks:
        blocked, err = _blocks_on_lock(local_db._LOCK, fn)
        report(f"P1 local read {name} serializes on _LOCK",
               blocked and not err,
               err or f"{name} did not block on _LOCK (shared read is un-serialized)")


# ── Stream C: /api/cover fallback to cached Musixmatch album art ───────────────
def test_cover_fallback_to_cached_mm():
    """Art-less track → /api/cover serves the cached Musixmatch cover
    (embedded → cached MM → 404). The cover URL flows cloud→local→cache→served."""
    _reset_local_db("cover_fallback")
    audio = _tmp / "No Art Track.mp3"
    audio.write_bytes(b"not real audio; mutagen finds no embedded pictures")
    original_cloud_add = local_app._cloud_add
    original_read_tags = local_app._read_tags
    original_fetch = local_app._fetch_cover_image
    try:
        # Match carries a Musixmatch cover URL (album_coverart resolved cloud-side).
        local_app._cloud_add = lambda metadata: {
            **_canonical_match(title="No Art Song", artist="No Art Artist", cid=5555),
            "commontrack_id": 5555,
            "match": {
                "matched_artist": "No Art Artist", "matched_title": "No Art Song",
                "confidence_band": "auto_accept", "has_lyrics": 1,
                "variant_recovered": False,
                "cover_url": "https://example.musixmatch.com/5555/cover800.jpg",
            },
        }
        local_app._read_tags = lambda fp: {
            "tags": {"artist": "No Art Artist", "title": "No Art Song"},
            "filename": audio.name,
            "audio": {"duration_s": 200.0, "container": "mp3"},
            "size_bytes": audio.stat().st_size,
        }
        local_app._fetch_cover_image = lambda url: (b"MMCOVERJPEG", "image/jpeg")
        r = LOCAL.post("/api/add", json={"file_path": str(audio), "writeback": False})
        report("/api/add for art-less track 200", r.status_code == 200, r.text)
        # cover URL remembered at classify time (lazy fetch later)
        cached = local_db.get_cover(local_app._conn, 5555)
        report("cover_url cached at classify time",
               cached["cover_url"] == "https://example.musixmatch.com/5555/cover800.jpg",
               str(cached))
        report("no bytes cached yet (lazy)", cached["art_bytes"] is None, str(cached.get("art_bytes")))
        # /api/cover: no embedded art → lazy fetch MM → cache → serve
        c = LOCAL.get("/api/cover", params={"file_path": str(audio)})
        report("/api/cover 200 for art-less track (MM fallback)",
               c.status_code == 200, f"{c.status_code} {c.text[:80]}")
        report("/api/cover serves fetched MM bytes", c.content == b"MMCOVERJPEG", repr(c.content))
        report("/api/cover content-type is image/*",
               (c.headers.get("content-type") or "").startswith("image"),
               c.headers.get("content-type"))
        # second hit served from cache (bytes now stored)
        cached2 = local_db.get_cover(local_app._conn, 5555)
        report("MM cover bytes cached after first fetch", cached2["art_bytes"] == b"MMCOVERJPEG",
               repr(cached2.get("art_bytes")))
    finally:
        local_app._cloud_add = original_cloud_add
        local_app._read_tags = original_read_tags
        local_app._fetch_cover_image = original_fetch


def test_cover_serves_pre_cached_bytes():
    """Already-cached bytes are served with ZERO fetching (cache-hit path)."""
    _reset_local_db("cover_precached")
    audio = _tmp / "Precached Track.mp3"
    audio.write_bytes(b"no embedded art here either")
    local_db.upsert(local_app._conn, str(audio), _canonical_match(
        title="Precached", artist="Artist", cid=6666))
    local_db.set_cover_bytes(local_app._conn, 6666, b"CACHEDART", "image/jpeg")
    fetch_calls = {"n": 0}

    def _spy_fetch(url):
        fetch_calls["n"] += 1
        return None  # if it were called, cover would be None → 404

    original_fetch = local_app._fetch_cover_image
    local_app._fetch_cover_image = _spy_fetch
    try:
        c = LOCAL.get("/api/cover", params={"file_path": str(audio)})
        report("/api/cover serves pre-cached MM bytes",
               c.status_code == 200 and c.content == b"CACHEDART", repr(c.content))
        report("no fetch when bytes already cached", fetch_calls["n"] == 0, str(fetch_calls["n"]))
    finally:
        local_app._fetch_cover_image = original_fetch


def test_cover_404_when_no_cover_anywhere():
    """Art-less track with NO Musixmatch cover → /api/cover still 404s
    (fallback chain terminates cleanly; embedded → cached MM → 404)."""
    _reset_local_db("cover_404")
    audio = _tmp / "No Cover At All.mp3"
    audio.write_bytes(b"no art, no match, nothing")
    local_db.upsert(local_app._conn, str(audio), _canonical_match(
        title="No Cover", artist="Artist", cid=7777))
    # NOTE: no set_cover_url / set_cover_bytes → cover_cache has nothing for 7777
    c = LOCAL.get("/api/cover", params={"file_path": str(audio)})
    report("/api/cover 404 when no embedded + no MM cover",
           c.status_code == 404, f"{c.status_code}")


if __name__ == "__main__":
    print("Phase 3 endpoints + migration:")
    test_health_capabilities()
    test_charts_shape()
    test_charts_endpoint()
    test_charts_missing_dir_empty()
    test_detail_no_match()
    test_detail_whitelist_structure()
    test_detail_never_persists()
    test_migration_idempotent()
    test_upsert_roundtrip_dj_metadata()
    test_sort_nan_sink()
    test_sort_duration_empty()
    test_rating_roundtrip()
    test_add_preserves_file_display_title_vs_canonical_match()
    test_add_rejects_unsupported_and_drm_files()
    test_ingest_preserves_payload_display_identity_on_match()
    test_ingest_source_key_prevents_commontrack_collapse()
    test_native_drop_matches_dnd_paths_to_names()
    test_ui_adapter_file_path_and_native_drop_contracts()
    test_remove_endpoint()
    test_local_charts_serves_fixtures()
    test_settings_writeback_managed_flag()
    test_retag_endpoint_writes_lv_block_and_preserves_file()
    test_cloud_add_accepts_isrc_only()
    test_cloud_add_no_match_echoes_attempted()
    test_local_no_match_attempted_persists_to_library()
    test_local_db_pass6_schema()
    test_metadata_endpoint()
    test_custom_vibes_crud()
    test_logs_endpoint_sanitized_and_local_only()
    test_columns_endpoint_roundtrip()
    test_i7_chart_config_and_sidebar_order_endpoints()
    test_cloud_derived_includes_moods_themes()
    test_add_persists_moods_themes()
    test_add_persists_valid_file_on_cloud_no_match()
    test_cloud_add_matched_no_analysis_surfaces_fields()
    test_cloud_add_clean_pool_override()
    test_cloud_add_cache_concurrent_thread_safe()
    test_local_db_reads_serialize_on_lock()
    test_cover_fallback_to_cached_mm()
    test_cover_serves_pre_cached_bytes()
    test_cover_404_when_no_cover_anywhere()
    print(f"\nResults: {passed} passed, {failed} failed, {passed + failed} total")
    print("STATUS:", "ALL TESTS PASSED" if not failed else "FAILURES")
    sys.exit(1 if failed else 0)
