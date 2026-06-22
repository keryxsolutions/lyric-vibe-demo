"""
LyricVibe — ISRC threading + match-banding regression tests (issue 6).

Reproduces and locks the fix for: tracks that HAVE an ISRC were wrongly marked
``no_match`` because the captured ISRC was sent to the cloud but never forwarded
to Musixmatch's matcher as ``track_isrc``. Also locks the new distinction between
'matched but no analysis' (has_lyrics=0) and a genuine 'no match'.

Layer: integration through the public cloud boundary — FastAPI ``TestClient`` on
the real ``cloud_app.app`` — with the Musixmatch network layer
(``fetch_musixmatch._api_get``, the lowest call) monkeypatched so every endpoint
helper (match_track / get_analysis / track.search) is faithfully driven offline.
No API key, no live calls, deterministic.

Self-contained: mirrors the repo's custom ``report()`` harness (no pytest); env
overrides set BEFORE importing the app (it connects/seeds at import time), and
``MUSIXMATCH_API_KEY`` is set truthy so ``/api/add`` does not short-circuit 503.

Run:  .venv/bin/python tests/test_isrc_threading.py
"""

import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "scripts"))

# ── Env MUST be set before importing the app (connects + seeds at import) ─────
_tmp = Path(tempfile.mkdtemp(prefix="lv_isrc_"))
os.environ["SERVER_DB_PATH"] = str(_tmp / "srv.sqlite")
os.environ["LYRICVIBE_SEED_PATH"] = str(_tmp / "no_seed.json")  # skip demo seeding
# Truthy key so /api/add proceeds past the 503 gate; no live calls are made
# because we monkeypatch the network layer below.
os.environ["MUSIXMATCH_API_KEY"] = "test-key-not-used"

from fastapi.testclient import TestClient  # noqa: E402

import cloud_app  # noqa: E402
import fetch_musixmatch  # noqa: E402

CLOUD = TestClient(cloud_app.app)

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


# Minimal but non-empty analysis so classifier.classify() runs (analyzed path).
_ANALYSIS = {
    "rating": {"audience": "PG"},
    "moderation": {"needs_moderation": False, "categories": []},
    "explicitness": {"explicit_expressions": []},
    "moods": {"main_moods": []},
    "themes": {"main_themes": []},
    "religion": {"has_references": False},
}


def _install_fake_api(track, analysis, search_variants=None):
    """Replace ``fetch_musixmatch._api_get`` with an offline stub and capture the
    params each endpoint receives. Returns (captured, restore_callable).

    ``captured`` maps endpoint -> list of param dicts (the params the helper
    passed, BEFORE the apikey is appended)."""
    captured: dict[str, list[dict]] = {}
    search_variants = search_variants or []
    original = fetch_musixmatch._api_get

    def fake_api_get(endpoint, params):
        captured.setdefault(endpoint, []).append(dict(params))
        if endpoint == "matcher.track.get":
            return ({"track": track} if track else {}), {"status_code": 200}
        if endpoint == "track.lyrics.analysis.get":
            if analysis:
                return {"analysis": analysis}, {"status_code": 200}
            return None, {"status_code": 404, "hint": "not found"}
        if endpoint == "track.search":
            return {"track_list": [{"track": v} for v in search_variants]}, {"status_code": 200}
        return None, {"status_code": 404}

    fetch_musixmatch._api_get = fake_api_get

    def restore():
        fetch_musixmatch._api_get = original

    return captured, restore


# ── Test 1: THREADING (core regression) ───────────────────────────────────────
def test_isrc_threaded_to_matcher():
    """A track with an ISRC but a title/artist that would NOT fuzzy-match must
    still forward the normalized ``track_isrc`` to matcher.track.get.

    On pre-fix code (match_track never adds track_isrc) the captured params lack
    ``track_isrc`` and this test FAILS; after the fix it passes."""
    track = {"commontrack_id": 555, "track_id": 999, "artist_name": "Real Artist",
             "track_name": "Real Title", "has_lyrics": 1, "track_isrc": "USUM71205367"}
    captured, restore = _install_fake_api(track, _ANALYSIS)
    try:
        r = CLOUD.post("/api/add", json={
            "artist": "Garbled Nonmatching Artist ###",
            "title": "Totally Different Title @@@",
            "isrc": "  usum71205367  ",  # lower + whitespace → normalized
        })
    finally:
        restore()
    matcher_calls = captured.get("matcher.track.get", [])
    report("matcher.track.get was called", len(matcher_calls) == 1, str(captured.keys()))
    params = matcher_calls[0] if matcher_calls else {}
    report("normalized track_isrc forwarded to matcher (CORE REGRESSION)",
           params.get("track_isrc") == "USUM71205367", str(params))
    report("q_artist/q_track still sent alongside ISRC",
           params.get("q_artist") == "Garbled Nonmatching Artist ###"
           and params.get("q_track") == "Totally Different Title @@@", str(params))
    j = r.json()
    report("ISRC-resolved track is not no_match", j.get("reason") != "no_match", str(j)[:200])


# ── Test 2: AUTO-ACCEPT (ISRC-resolved, confidence=None, has_lyrics=1) ─────────
def test_isrc_resolved_auto_accepts():
    track = {"commontrack_id": 600, "track_id": 1000, "artist_name": "Manish Vyas",
             "track_name": "Shiva Shakti", "has_lyrics": 1, "track_isrc": "USWS41616406"}
    captured, restore = _install_fake_api(track, _ANALYSIS)
    try:
        r = CLOUD.post("/api/add", json={
            "artist": "Manish Vyas", "title": "Shiva Shakti", "isrc": "USWS41616406"})
    finally:
        restore()
    j = r.json()
    report("add 200", r.status_code == 200, r.text[:200])
    report("auto-accept: matched True", j.get("matched") is True, str(j)[:200])
    report("auto-accept: NOT no_match", j.get("reason") != "no_match", str(j)[:200])
    report("auto-accept: status=matched (analyzed)", j.get("status") == "matched", str(j.get("status")))
    match = j.get("match") or {}
    report("auto-accept: isrc_resolved flagged", match.get("isrc_resolved") is True, str(match))
    report("auto-accept: confidence_band=auto_accept (confidence None tolerated)",
           match.get("confidence_band") == "auto_accept", str(match))


# ── Test 3: HAS_LYRICS=0 → 'matched, no analysis / needs review' ───────────────
def test_isrc_resolved_no_analysis_is_needs_review():
    track = {"commontrack_id": 700, "track_id": 1100, "artist_name": "Manish Vyas",
             "track_name": "Shiva Shakti", "has_lyrics": 0, "track_isrc": "USWS41616406"}
    # analysis=None on every id AND no usable search variant → cannot recover.
    captured, restore = _install_fake_api(track, None, search_variants=[])
    try:
        r = CLOUD.post("/api/add", json={
            "artist": "Manish Vyas", "title": "Shiva Shakti", "isrc": "USWS41616406"})
    finally:
        restore()
    j = r.json()
    report("no-analysis: add 200", r.status_code == 200, r.text[:200])
    report("no-analysis: matched True (identity resolved)", j.get("matched") is True, str(j)[:200])
    report("no-analysis: NOT no_match", j.get("reason") != "no_match", str(j)[:200])
    report("no-analysis: distinct status=matched_no_analysis",
           j.get("status") == "matched_no_analysis", str(j.get("status")))
    report("no-analysis: exact needs-review message",
           j.get("message") == cloud_app.MSG_NO_ANALYSIS, str(j.get("message")))
    match = j.get("match") or {}
    report("no-analysis: status mirrored into match",
           match.get("status") == "matched_no_analysis", str(match))
    report("no-analysis: ISRC identity still auto-accepted",
           match.get("confidence_band") == "auto_accept" and match.get("isrc_resolved") is True,
           str(match))


# ── Test 4: NO-ISRC unchanged (regression guard for the fuzzy path) ────────────
def test_no_isrc_still_resolves_via_fuzzy():
    track = {"commontrack_id": 800, "track_id": 1200, "artist_name": "DaBaby",
             "track_name": "POP DAT THANG", "has_lyrics": 1}
    captured, restore = _install_fake_api(track, _ANALYSIS)
    try:
        r = CLOUD.post("/api/add", json={"artist": "DaBaby", "title": "Pop That Thang"})
    finally:
        restore()
    j = r.json()
    params = (captured.get("matcher.track.get") or [{}])[0]
    report("no-isrc: matcher called with q_artist/q_track only",
           params.get("q_artist") == "DaBaby" and params.get("q_track") == "Pop That Thang"
           and "track_isrc" not in params, str(params))
    report("no-isrc: matched True", j.get("matched") is True, str(j)[:200])
    report("no-isrc: status=matched", j.get("status") == "matched", str(j.get("status")))
    match = j.get("match") or {}
    report("no-isrc: isrc_resolved False", match.get("isrc_resolved") is False, str(match))
    report("no-isrc: has_lyrics=1 still auto_accept",
           match.get("confidence_band") == "auto_accept", str(match))


# ── Test 5: genuine no_match preserved ─────────────────────────────────────────
def test_genuine_no_match_preserved():
    captured, restore = _install_fake_api(None, None)  # matcher returns no track
    try:
        r = CLOUD.post("/api/add", json={
            "artist": "Nobody XYZ", "title": "No Such Song 999", "isrc": "ZZUNKNOWN0001"})
    finally:
        restore()
    j = r.json()
    report("genuine no_match: matched False", j.get("matched") is False, str(j)[:200])
    report("genuine no_match: reason=no_match", j.get("reason") == "no_match", str(j)[:200])
    report("genuine no_match: NOT matched_no_analysis",
           j.get("status") != "matched_no_analysis", str(j)[:200])


if __name__ == "__main__":
    print("ISRC threading + match-banding (issue 6):")
    test_isrc_threaded_to_matcher()
    test_isrc_resolved_auto_accepts()
    test_isrc_resolved_no_analysis_is_needs_review()
    test_no_isrc_still_resolves_via_fuzzy()
    test_genuine_no_match_preserved()
    print(f"\nResults: {passed} passed, {failed} failed, {passed + failed} total")
    print("STATUS:", "ALL TESTS PASSED" if not failed else "FAILURES")
    sys.exit(1 if failed else 0)
