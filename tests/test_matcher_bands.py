"""
LyricVibe — matcher auto-accept gate (`pool_edit_aware`) regression tests.

Locks the canonical accept/reject behavior of the ID-1 auto-accept rule
(`b_pool_edit_aware` + its helpers in `scripts/eval_matcher_bands.py`) so the
spec-ratified rule doesn't regress when reimplemented in the real pipeline.

Self-contained: builds synthetic matcher-result records — no corpus, audio, or API
key needed. Mirrors the repo's custom `report()` test style (no pytest).

Run:  .venv/bin/python tests/test_matcher_bands.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import eval_matcher_bands as e  # noqa: E402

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


def rec(*, q_artist="", q_track="", q_title_raw="", r_artist="", r_title="",
        conf=None, has_lyrics=None, status=200, isrc=False, track_isrc=None,
        file_isrc=None, filename=None, search_top=None):
    """Minimal corpus-shaped record for the gate. `search_top`:
       list[dict]  → search ran, these are the has_lyrics=1 candidates;
       []          → search ran, found nothing;
       None        → search never ran (conservative Review path)."""
    method = "isrc" if isrc else "fuzzy_normalized"
    fname = filename or f"{q_artist} - {q_track}.mp3"
    return {
        "query": {"method": method, "q_artist": q_artist, "q_track": q_track,
                  "q_title_raw": q_title_raw or q_track},
        "tags": {"title": q_title_raw or q_track, "artist": q_artist},
        "file": {"filename": fname},
        "isrc": file_isrc,
        "matcher": {"status_code": status, "confidence": conf, "mode": None,
                    "track": {"track_name": r_title, "artist_name": r_artist,
                              "has_lyrics": has_lyrics, "track_isrc": track_isrc}},
        "search_candidates": ({"top": search_top} if search_top is not None else None),
    }


# ── core_title_agrees ────────────────────────────────────────────────────────

def test_core_title_agrees():
    print("\n=== core_title_agrees (pool-edit-stripped title match) ===")
    report("DaBaby 'Pop That Ting' vs 'POP DAT THANG' → agree",
           e.core_title_agrees("pop that thang", "POP DAT THANG")[0])
    report("Shaggy 'Luv Me…[Dj Allan Reggae Redrum]' vs 'Luv Me…(feat. Samantha Cole)' → agree",
           e.core_title_agrees("luv me luv me [dj allan reggae redrum]",
                               "Luv Me, Luv Me (feat. Samantha Cole)")[0])
    report("Dash Berlin 'man on the run' vs '…(With Cerf, Mitiska & Jaren)' → agree",
           e.core_title_agrees("man on the run",
                               "Man On the Run (With Cerf, Mitiska & Jaren)")[0])
    report("Becky Hill 'lasttime' vs 'Last Time (Acoustic)' → agree (identity; veto handles variant)",
           e.core_title_agrees("lasttime", "Last Time (Acoustic)")[0])
    report("Artbat 'dance' vs 'Be' → disagree",
           not e.core_title_agrees("dance", "Be")[0])


# ── recording_variant_mismatch ───────────────────────────────────────────────

def test_recording_variant_mismatch():
    print("\n=== recording_variant_mismatch (different-recording veto) ===")
    # SHOULD veto — a different-recording marker in the return, absent from the file.
    # (Table-driven: uniform shape; assert both the veto AND the exact marker hit.)
    for marker, r_title in [
        ("acoustic", "Last Time (Acoustic)"),
        ("dub", "Song (Dub Mix)"),
        ("club", "Song (Club Mix)"),
        ("acapella", "Lovers In A Past Life (Acapella)"),
    ]:
        veto, hits = e.recording_variant_mismatch(
            rec(q_track="song", r_title=r_title, filename="Artist - Song.mp3"))
        report(f"returned {r_title!r} not in file → veto (hit={marker})",
               veto and marker in hits)
    # SHOULD NOT veto — DJ-pool / label-official variants are STRIPPED, not vetoed.
    for r_title, why in [
        ("Song (Radio Edit)", "label-official, stripped"),
        ("Song (Intro Edit)", "DJ-pool, stripped"),
    ]:
        veto, _ = e.recording_variant_mismatch(
            rec(q_track="song", r_title=r_title, filename="Artist - Song.mp3"))
        report(f"{r_title!r} NOT vetoed ({why})", not veto)
    # Edge cases (distinct shape each, kept individual for diagnosis):
    # A DJ-pool 'Acapella Out' file is not falsely vetoed by an acapella return:
    veto, _ = e.recording_variant_mismatch(
        rec(q_track="song", r_title="Song (Acapella)", filename="Artist - Song (Acapella Out).mp3"))
    report("file '(Acapella Out)' + returned '(Acapella)' → NOT vetoed (file claims acapella)",
           not veto)
    # Word-boundary: 'club' must not fire inside the title word 'Clubland':
    veto, _ = e.recording_variant_mismatch(
        rec(q_track="clubland", r_title="Clubland", filename="Artist - Clubland.mp3"))
    report("'Clubland' (title word) → NOT vetoed (word-boundary)", not veto)


# ── _lyrics_variant_exists ───────────────────────────────────────────────────

def test_lyrics_variant_exists():
    print("\n=== _lyrics_variant_exists (wrong-variant vs coverage gap) ===")
    report("same-song has_lyrics=1 variant present → True (wrong-variant; recover)",
           e._lyrics_variant_exists(rec(
               q_artist="warren g", q_track="regulate",
               search_top=[{"has_lyrics": 1, "artist_name": "Warren G",
                            "track_name": "Regulate"}])))
    report("only DIFFERENT-artist has_lyrics=1 candidates → False (coverage gap)",
           e._lyrics_variant_exists(rec(
               q_artist="redd", q_track="immigrant song",
               search_top=[{"has_lyrics": 1, "artist_name": "Led Zeppelin",
                            "track_name": "Immigrant Song"}])) is False)
    report("search ran, empty pool → False (coverage gap)",
           e._lyrics_variant_exists(rec(q_artist="x", q_track="y", search_top=[])) is False)


# ── b_pool_edit_aware (end-to-end) ───────────────────────────────────────────

def test_pool_edit_aware():
    print("\n=== b_pool_edit_aware (auto-accept rule, canonical cases) ===")
    # ACCEPT — identity correct + has_lyrics=1
    report("DaBaby (conf 930, hl 1) → ACCEPT",
           e.b_pool_edit_aware(rec(q_artist="dababy", q_track="pop that thang",
                                   r_artist="DaBaby", r_title="POP DAT THANG",
                                   conf=930, has_lyrics=1)))
    report("Shaggy appended-credit pool edit (conf 950, hl 1) → ACCEPT",
           e.b_pool_edit_aware(rec(
               q_artist="shaggy", q_track="luv me luv me [dj allan reggae redrum]",
               r_artist="Shaggy", r_title="Luv Me, Luv Me (feat. Samantha Cole)",
               conf=950, has_lyrics=1)))
    # REJECT — recording-variant veto (has_lyrics=1 wrong-variant)
    report("Becky Hill → 'Last Time (Acoustic)' (conf 950, hl 1) → REJECT (acoustic veto)",
           not e.b_pool_edit_aware(rec(q_artist="becky hill", q_track="lasttime",
                                       r_artist="Becky Hill", r_title="Last Time (Acoustic)",
                                       conf=950, has_lyrics=1)))
    report("Calvin Harris → '(Acapella)' → REJECT (acapella veto)",
           not e.b_pool_edit_aware(rec(q_artist="calvin harris", q_track="lovers in a past life",
                                       r_artist="Calvin Harris",
                                       r_title="Lovers In A Past Life (Acapella)",
                                       conf=1000, has_lyrics=1)))
    report("Original file → '(Dub Mix)' return → REJECT (dub veto)",
           not e.b_pool_edit_aware(rec(q_artist="a", q_track="song", r_artist="A",
                                       r_title="Song (Dub Mix)", conf=1000, has_lyrics=1)))
    # REJECT — wrong identity
    report("Artbat 'Dance'→'Be' (conf 827) → REJECT (below 900 + core disagrees)",
           not e.b_pool_edit_aware(rec(
               q_artist="artbat steve angello laidback luke", q_track="dance",
               r_artist="Laidback Luke feat. Steve Angello", r_title="Be",
               conf=827, has_lyrics=0)))
    # ACCEPT — coverage gap (ISRC-exact, has_lyrics=0, no variant)
    report("Manish Vyas (ISRC-exact, hl 0, no variant) → ACCEPT (coverage gap, flag lyrics)",
           e.b_pool_edit_aware(rec(
               isrc=True, file_isrc="USWS41616406", track_isrc="USWS41616406",
               q_artist="manish vyas", q_track="shiva shakti",
               r_artist="Manish Vyas", r_title="Shiva Shakti",
               conf=None, has_lyrics=0,
               search_top=[{"has_lyrics": 1, "artist_name": "RonavataR",
                            "track_name": "Shakti & Shiva"}])))  # different artist
    # REJECT — wrong-variant (has_lyrics=0 but a same-song has_lyrics=1 variant exists)
    report("Warren G (hl 0, has_lyrics=1 variant exists) → REJECT (recover via search)",
           not e.b_pool_edit_aware(rec(
               q_artist="warren g", q_track="regulate", r_artist="Warren G",
               r_title="Regulate", conf=1000, has_lyrics=0,
               search_top=[{"has_lyrics": 1, "artist_name": "Warren G",
                            "track_name": "Regulate (Above the Rim)"}])))
    # REJECT — has_lyrics=0 and search never ran (conservative)
    report("hl 0 + search never ran → REJECT (conservative Review)",
           not e.b_pool_edit_aware(rec(q_artist="a", q_track="song", r_artist="A",
                                       r_title="Song", conf=950, has_lyrics=0,
                                       search_top=None)))
    # REJECT — no metadata (data missing)
    report("no track / 404 → REJECT (data missing)",
           not e.b_pool_edit_aware(rec(q_artist="x", q_track="y", status=404,
                                       r_artist="", r_title="", conf=None)))


def test_variant_preference():
    """#14 wrong-variant matching (Stream A). Locks the variant-aware re-ranker in
    cloud_app against the five reported wrong-variant examples + parse/guardrail
    cases. Self-contained: synthetic Musixmatch-shaped candidate dicts, no API."""
    print("\n=== #14 variant-aware candidate selection (wrong-variant fix) ===")
    import os as _os
    import tempfile as _tf
    # cloud_app connects + seeds its DB at import → point it at a throwaway DB and
    # skip seeding so this test stays side-effect-free and deterministic.
    _os.environ["SERVER_DB_PATH"] = str(Path(_tf.mkdtemp(prefix="lv_mb_")) / "srv.sqlite")
    _os.environ["LYRICVIBE_SEED_PATH"] = "/nonexistent/seed.json"
    _os.environ.pop("MUSIXMATCH_API_KEY", None)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    import cloud_app as c

    def trk(title, artist, cid, hl=1, hla=1, rating=50):
        return {"track_name": title, "artist_name": artist, "commontrack_id": cid,
                "has_lyrics": hl, "has_lyrics_analysis": hla, "track_rating": rating}

    def pick(file_title, artist, matched, cands):
        """commontrack_id the re-ranker would use (matched's if it keeps it)."""
        fp = c.classify_title_variant(file_title)
        best = c._pick_variant_candidate(fp, artist, file_title, matched, cands)
        return (best or matched)["commontrack_id"]

    # ── variant-marker parsing ──────────────────────────────────────────────
    p = c.classify_title_variant("all night (mmp intro edit)")
    report("parse: 'mmp intro edit' → DJ-pool, NOT a named remix",
           p["dj_pool_markers"] == {"intro_edit"} and p["named_remix"] is None
           and p["is_dj_pool_only"], p)
    p = c.classify_title_variant("american boy [bvrnout remix] (intro edit)")
    report("parse: '[bvrnout remix]' → named remix 'bvrnout'",
           p["named_remix"] == "bvrnout" and "intro_edit" in p["dj_pool_markers"], p)
    p = c.classify_title_variant("do it to it (extended mix)")
    report("parse: '(extended mix)' → label marker, not a named remix",
           p["label_markers"] == {"extended_mix"} and p["named_remix"] is None, p)
    report("parse: '(miss monique extended remix)' → named remix",
           c._extract_named_remix("beautiful people (miss monique extended remix)") == "miss monique")
    report("parse: '(ts7 remix radio edit)' → named remix",
           c._extract_named_remix("american boy (ts7 remix radio edit)") == "ts7")
    report("parse: '(radio edit)' is NOT a named remix",
           c._extract_named_remix("song (radio edit)") is None)
    report("parse: '(super clean)' is a clean variant",
           c.classify_title_variant("song (super clean)")["is_clean_variant"])
    # Dash-suffix variants (Musixmatch format: 'X - TS7 Remix', 'X - Tiësto Remix')
    report("parse: dash-suffix 'X - TS7 Remix' → named remix 'ts7'",
           c._extract_named_remix("American Boy - TS7 Remix") == "ts7")
    report("parse: dash-suffix 'X - Tiësto Remix' → named remix 'tiesto'",
           c._extract_named_remix("Do It To It - Tiësto Remix") == "tiesto")
    report("parse: dash-suffix 'X - No Rap Version' is NOT a named remix",
           c._extract_named_remix("American Boy - No Rap Version") is None)

    # ── the five reported wrong-variant examples (docs/issues_8.md) ──────────
    report("ex1 'beautiful people' → canonical, not '(miss monique extended remix)'",
           pick("beautiful people", "david guetta & sia",
                trk("Beautiful People (Miss Monique Extended Remix)",
                    "David Guetta feat. Sia & Miss Monique", 1),
                [trk("Beautiful People", "David Guetta & Sia", 2)]) == 2)
    report("ex2 'do it to it (extended mix)' → extended mix, not bare radio cut",
           pick("do it to it (extended mix)", "acraze",
                trk("Do It To It", "Acraze feat. Cherrish", 1),
                [trk("Do It To It (Extended Mix)", "Acraze", 2)]) == 2)
    report("ex3 'all night (mmp intro edit)' → canonical, not '(radio edit)'",
           pick("all night (mmp intro edit)", "taf",
                trk("All Night (Radio Edit)", "TAF", 1),
                [trk("All Night", "TAF", 2)]) == 2)
    report("ex4a 'american boy [bvrnout remix]' → bvrnout remix when present",
           pick("american boy [bvrnout remix] (intro edit)", "estelle",
                trk("American Boy (TS7 Remix Radio Edit)", "Estelle", 1),
                [trk("American Boy", "Estelle", 2),
                 trk("American Boy (Bvrnout Remix)", "Estelle", 3)]) == 3)
    report("ex4b 'american boy [bvrnout remix]' → canonical when bvrnout absent (never ts7)",
           pick("american boy [bvrnout remix] (intro edit)", "estelle",
                trk("American Boy (TS7 Remix Radio Edit)", "Estelle", 1),
                [trk("American Boy", "Estelle", 2)]) == 2)
    report("ex5 'around the world (intro edit)' → canonical, not '[extended mix]'",
           pick("around the world (intro edit)", "kshmr",
                trk("Around the World (feat. Noumenn) [Extended Mix]", "KSHMR", 1),
                [trk("Around the World", "KSHMR", 2)]) == 2)
    # Live-mirrored case 4: dash-suffix wrong remix + a canonical in the pool →
    # prefer the canonical (the bvrnout remix the file names is absent).
    report("ex4-live 'american boy [bvrnout remix]' vs dash-suffix 'TS7 Remix' → canonical",
           pick("american boy [bvrnout remix] (intro edit)", "estelle",
                trk("American Boy - TS7 Remix", "Estelle", 1),
                [trk("American Boy", "Estelle", 2)]) == 2)

    # ── guardrails ──────────────────────────────────────────────────────────
    plain = c.classify_title_variant("some random song")
    report("no-rerank: plain file + plain match (no extra search call)",
           not c._needs_variant_rerank(plain, "Some Random Song"))
    report("rerank: plain file + named-remix match triggers re-rank",
           c._needs_variant_rerank(plain, "Some Random Song (Foo Remix)"))
    report("guard: a different higher-rated named remix is still rejected",
           pick("song [alpha remix]", "art",
                trk("Song (Alpha Remix)", "Art", 1),
                [trk("Song (Beta Remix)", "Art", 2, rating=99)]) == 1)
    report("guard: unjustified '(Acoustic)' candidate deprioritized vs canonical",
           pick("some song", "art",
                trk("Some Song (Acoustic)", "Art", 1),
                [trk("Some Song", "Art", 2)]) == 2)


if __name__ == "__main__":
    print("matcher auto-accept gate (pool_edit_aware) — regression tests")
    test_core_title_agrees()
    test_recording_variant_mismatch()
    test_lyrics_variant_exists()
    test_pool_edit_aware()
    test_variant_preference()
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
