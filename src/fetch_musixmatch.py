"""
LyricVibe Musixmatch Data Fetcher
=================================

Fetches real track metadata, lyrics analysis, and (by default) lyrics text from
the Musixmatch Pro API for the test corpus, storing structured JSON fixtures
under ``test_data/musixmatch/``. These fixtures let the prototype, classifier,
and tests run against real API response shapes instead of hand-written mocks.

Requires ``MUSIXMATCH_API_KEY`` in ``.env`` (copy from ``.env.example``).

Usage
-----
    # Fetch/refresh the whole corpus (skips cached tracks unless --force)
    .venv/bin/python src/fetch_musixmatch.py

    # Ignore cache and re-fetch every track
    .venv/bin/python src/fetch_musixmatch.py --force

    # Store lyrics text too (default). Use --no-lyrics to skip lyrics entirely.
    .venv/bin/python src/fetch_musixmatch.py --no-lyrics

    # Fetch one specific track
    .venv/bin/python src/fetch_musixmatch.py --track "Warren G" "Regulate"

What it stores
--------------
Each fixture (``test_data/musixmatch/<slug>.json``) contains:

    {
      "artist": ..., "title": ..., "slug": ...,
      "fetched_at": "ISO timestamp",
      "api_base": "https://api.musixmatch.com",
      "track":     { ... full matcher.track.get track object ... } | null,
      "analysis":  { ... track.lyrics.analysis.get dimensions ... } | null,
      "lyrics":    { ... track.lyrics.get lyrics object ...     } | null,
      "telemetry": { per-call attempts, which id resolved, timings }
    }

Endpoints (see docs/api/musixmatch_*_api_reference.md)
- matcher.track.get            — resolve artist/title -> track metadata + IDs
- track.lyrics.analysis.get    — moods/themes/moderation/rating/entities/meaning
- track.lyrics.get             — full lyrics text

Identifier fallback
-------------------
A matched track may resolve to a ``commontrack_id`` variant that carries no
lyrics or analysis (``has_lyrics=0``). For the analysis and lyrics calls we
therefore try identifiers in order — commontrack_id, then track_id, then ISRC —
stopping at the first 200 response. A 404 advances to the next identifier; an
auth/plan/rights error (401/402/403) stops immediately because retrying cannot
help.

Variant fallback (matcher picked a no-data recording)
------------------------------------------------------
``matcher.track.get`` is fuzzy and can resolve to a recording variant that has
no lyrics or analysis even though the song has them on another variant. Seen
with "Warren G — Regulate": a French-ISRC variant 404'd on every identifier
while the canonical *Above The Rim* variant carried full data. When analysis
and lyrics both come back empty/404 for the matched variant, we call
``track.search`` with ``f_has_lyrics=1`` and ``f_has_lyrics_analysis=1``, score
the candidates, and re-fetch against the best variant. The original failed
match is preserved in ``telemetry.initial_match``; the chosen one in
``telemetry.variant_selected``. See ``docs/api/musixmatch_lyrics_catalog_api_reference.md``
("Matcher variant trap") for the full writeup.

Availability notes
------------------
- The Analysis endpoint requires a Pro/Enterprise plan; a 401/402/403 is recorded
  in telemetry and the ``analysis`` field is left null rather than failing.
- Some tracks are rights-restricted: ``lyrics_body`` comes back empty with a
  copyright notice. That is recorded, not treated as an error.
- Fixtures are written to ``test_data/musixmatch/`` which is gitignored: real API
  responses may contain Musixmatch-licensed content, so keep them local. Do not
  redistribute checked-in fixtures.

Exit codes: 0 = ran, 2 = no API key.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

# ── Environment loading ────────────────────────────────────────────────────
# Prefer python-dotenv (available in .venv) but stay self-sufficient: if it is
# not installed, parse .env ourselves so the script runs under any Python 3.11+.


def _load_env() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv()
        return
    except ImportError:
        pass
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists():
        return
    for raw in env_path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


_load_env()

API_BASE = os.getenv("MUSIXMATCH_API_BASE", "https://api.musixmatch.com").rstrip("/")
API_KEY = os.getenv("MUSIXMATCH_API_KEY", "").strip()
OUT_DIR = Path(__file__).resolve().parent.parent / "test_data" / "musixmatch"

# Default corpus: real test-audio tracks plus a couple of well-known tracks that
# tend to carry rich analysis data, so we get varied classification profiles.
DEFAULT_CORPUS: list[tuple[str, str, str]] = [
    ("Warren G", "Regulate", "warren_g_regulate"),
    ("DaBaby", "Pop That Thang", "dababy_pop_that_thang"),
    ("Manish Vyas", "Shiva Shakti", "manish_vyas_shiva_shakti"),
    ("Sammy Porter", "Elephunk Theme", "sammy_porter_elephunk_theme"),
    ("Miley Cyrus", "Flowers", "miley_cyrus_flowers"),
]


# ── HTTP layer ─────────────────────────────────────────────────────────────


def _api_get(endpoint: str, params: dict) -> tuple[Optional[dict], dict]:
    """GET /ws/1.1/<endpoint>?<params>&apikey=KEY.

    Returns (body, telemetry) where body is message.body on success or None on
    any failure. telemetry always carries status_code and timing.
    """
    t: dict = {"endpoint": endpoint}
    qs = urllib.parse.urlencode({**params, "apikey": API_KEY})
    url = f"{API_BASE}/ws/1.1/{endpoint}?{qs}"
    start = time.time()
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "LyricVibe/0.1 (dev data fetcher)"}
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        t["http_time_s"] = round(time.time() - start, 3)
        header = payload.get("message", {}).get("header", {})
        t["status_code"] = header.get("status_code")
        if t["status_code"] != 200:
            t["hint"] = header.get("hint", "")
        return payload.get("message", {}).get("body"), t
    except urllib.error.HTTPError as e:
        t["http_time_s"] = round(time.time() - start, 3)
        t["status_code"] = e.code
        try:  # Musixmatch usually returns a JSON body explaining the error
            payload = json.loads(e.read().decode("utf-8"))
            header = payload.get("message", {}).get("header", {})
            t["status_code"] = header.get("status_code", e.code)
            t["hint"] = header.get("hint", "")
        except Exception:
            t["hint"] = f"HTTP {e.code}"
        return None, t
    except Exception as e:  # network / timeout / parse
        t["http_time_s"] = round(time.time() - start, 3)
        t["status_code"] = None
        t["hint"] = str(e)
        return None, t


# ── Endpoint helpers ───────────────────────────────────────────────────────


def match_track(
    artist: str, title: str, isrc: Optional[str] = None
) -> tuple[Optional[dict], dict]:
    """Resolve artist/title (and, when available, ISRC) to a track object.

    ISRC is the authoritative 1:1 identity key (docs/research/matcher_corpus.md):
    when present we pass it to ``matcher.track.get`` as ``track_isrc`` so the
    matcher resolves on identity rather than fuzzy artist/title. We still send
    ``q_artist``/``q_track`` (the API accepts ISRC alone but the text fields are
    a harmless fallback). Mirrors scripts/build_matcher_corpus.py.
    """
    params = {"q_artist": artist, "q_track": title}
    if isrc:
        # Normalize: ISRCs are case-insensitive; strip surrounding whitespace.
        params["track_isrc"] = str(isrc).strip().upper()
    body, t = _api_get("matcher.track.get", params)
    track = body.get("track") if body else None
    return track, t


def search_tracks_with_analysis(artist: str, title: str) -> tuple[list[dict], dict]:
    """Search catalog variants that claim to have both lyrics and analysis."""
    body, t = _api_get(
        "track.search",
        {
            "q_artist": artist,
            "q_track": title,
            "f_has_lyrics": 1,
            "f_has_lyrics_analysis": 1,
            "page_size": 10,
        },
    )
    items = body.get("track_list", []) if body else []
    tracks = [item.get("track") for item in items if item.get("track")]
    t["result_count"] = len(tracks)
    return tracks, t


def _best_search_variant(artist: str, title: str, tracks: list[dict]) -> Optional[dict]:
    """Pick a likely canonical variant from track.search results."""
    artist_l = artist.casefold()
    title_l = title.casefold()

    def score(track: dict) -> tuple[int, int, int]:
        track_artist = str(track.get("artist_name", "")).casefold()
        track_title = str(track.get("track_name", "")).casefold()
        album = str(track.get("album_name", "")).casefold()
        points = 0
        if track_artist == artist_l:
            points += 100
        elif artist_l in track_artist:
            points += 50
        if track_title == title_l:
            points += 100
        elif title_l in track_title:
            points += 50
        if track.get("has_lyrics") == 1:
            points += 20
        if track.get("has_lyrics_analysis") == 1:
            points += 30
        if "above the rim" in album:
            points += 80
        elif "1994" in album or "regulate...g funk era" in album:
            points += 10
        if any(word in track_title for word in ("remix", "karaoke", "tribute", "cover")):
            points -= 20
        return (points, int(track.get("track_rating") or 0), -int(track.get("track_id") or 0))

    eligible = [
        t
        for t in tracks
        if t.get("has_lyrics") == 1
        and t.get("has_lyrics_analysis") == 1
        and title_l in str(t.get("track_name", "")).casefold()
        and artist_l in str(t.get("artist_name", "")).casefold()
    ]
    if not eligible:
        eligible = [
            t
            for t in tracks
            if t.get("has_lyrics") == 1
            and title_l in str(t.get("track_name", "")).casefold()
            and artist_l in str(t.get("artist_name", "")).casefold()
        ]
    return max(eligible, key=score) if eligible else None


def _id_params(track: dict) -> list[dict]:
    """Candidate identifier params, most-stable first. Used to fall back across
    IDs when a specific commontrack/track variant lacks lyrics or analysis."""
    ids: list[dict] = []
    if track.get("commontrack_id") is not None:
        ids.append({"commontrack_id": track["commontrack_id"]})
    if track.get("track_id") is not None:
        ids.append({"track_id": track["track_id"]})
    if track.get("track_isrc"):
        ids.append({"track_isrc": track["track_isrc"]})
    return ids


def _fetch_with_fallback(
    endpoint: str, id_params_list: list[dict], body_key: str
) -> tuple[Optional[dict], dict]:
    """Call <endpoint> with each id until one returns 200 with a body. A 404
    advances to the next identifier; an auth/plan/rights error (401/402/403)
    stops immediately since retrying cannot help. Returns the body value (or
    None) and merged telemetry listing every id attempted."""
    merged: dict = {"attempts": []}
    for idp in id_params_list:
        body, t = _api_get(endpoint, idp)
        ident = next(iter(idp.values()))
        merged["attempts"].append({"id": ident, **t})
        status = t.get("status_code")
        if status == 200 and body and body.get(body_key):
            merged["status_code"] = 200
            merged["resolved_with"] = ident
            return body.get(body_key), merged
        if status not in (200, 404, None):
            # Auth/plan/rights error — record and stop.
            merged["status_code"] = status
            merged["hint"] = t.get("hint", "")
            return None, merged
    merged["status_code"] = (
        merged["attempts"][-1].get("status_code") if merged["attempts"] else None
    )
    last_hint = next(
        (a.get("hint") for a in reversed(merged["attempts"]) if a.get("hint")), ""
    )
    if last_hint:
        merged["hint"] = last_hint
    return None, merged


def get_analysis(track: dict) -> tuple[Optional[dict], dict]:
    return _fetch_with_fallback(
        "track.lyrics.analysis.get", _id_params(track), "analysis"
    )


def get_lyrics(track: dict) -> tuple[Optional[dict], dict]:
    return _fetch_with_fallback("track.lyrics.get", _id_params(track), "lyrics")


def get_translation(track: dict, selected_language: str) -> tuple[Optional[dict], dict]:
    """Line-aligned translation via ``track.lyrics.translation.get``.

    Mirrors :func:`get_lyrics`' identifier fallback, appending
    ``selected_language`` to each candidate id. Returns the ``message.body.lyrics``
    object, which carries both the original ``lyrics_body`` and the line-aligned
    ``lyrics_translated.lyrics_body``.

    Same-language trap: when ``selected_language`` equals the record's declared
    language (or no translation exists), the call still returns 200 but
    ``lyrics_translated`` is an empty ``{}`` — see
    ``docs/api/musixmatch_lyrics_catalog_api_reference.md`` ("Same-language and
    mixed-language behavior"). Callers must treat an empty/missing
    ``lyrics_translated.lyrics_body`` as "no translation available".
    Enterprise-gated on a paid plan; the Scale contest key returns 200.
    """
    id_params = [{**idp, "selected_language": selected_language} for idp in _id_params(track)]
    return _fetch_with_fallback(
        "track.lyrics.translation.get", id_params, "lyrics"
    )


# ── Orchestration ──────────────────────────────────────────────────────────


def fetch_one(
    artist: str,
    title: str,
    slug: str,
    with_lyrics: bool = True,
    force: bool = False,
) -> tuple[Optional[dict], dict]:
    """Resolve, fetch analysis (+lyrics), cache to disk. Returns (record, summary)."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUT_DIR / f"{slug}.json"

    if out_path.exists() and not force:
        with open(out_path) as f:
            record = json.load(f)
        record.setdefault("telemetry", {})["action"] = "cache_hit"
        return record, _summarize(record)

    telemetry: dict = {"action": "fetched", "calls": []}
    record: dict = {
        "artist": artist,
        "title": title,
        "slug": slug,
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "api_base": API_BASE,
        "track": None,
        "analysis": None,
        "lyrics": None,
        "telemetry": telemetry,
    }

    # 1. Resolve track
    track, tt = match_track(artist, title)
    telemetry["calls"].append({"step": "match", **tt})
    if not track:
        telemetry["action"] = "match_failed"
        _write(out_path, record)
        return record, _summarize(record)
    record["track"] = track

    # 2. Analysis (plan-gated) — try commontrack_id, then track_id, then ISRC
    analysis, at = get_analysis(track)
    telemetry["calls"].append({"step": "analysis", **at})
    record["analysis"] = analysis

    # 3. Lyrics (rights-gated) — same identifier fallback; skip if opted out
    if with_lyrics:
        lyrics, lt = get_lyrics(track)
        telemetry["calls"].append({"step": "lyrics", **lt})
        record["lyrics"] = lyrics

    # matcher.track.get can pick a no-lyrics/no-analysis recording variant. If
    # both downstream calls fail, use track.search with availability filters to
    # find a richer canonical variant, while preserving the initial failed IDs.
    if not record["analysis"] and (not with_lyrics or not record["lyrics"]):
        telemetry["initial_match"] = {
            "track_id": track.get("track_id"),
            "commontrack_id": track.get("commontrack_id"),
            "track_isrc": track.get("track_isrc"),
            "artist_name": track.get("artist_name"),
            "track_name": track.get("track_name"),
        }
        candidates, st = search_tracks_with_analysis(artist, title)
        telemetry["calls"].append({"step": "track_search", **st})
        variant = _best_search_variant(artist, title, candidates)
        if variant:
            telemetry["variant_selected"] = {
                "track_id": variant.get("track_id"),
                "commontrack_id": variant.get("commontrack_id"),
                "track_isrc": variant.get("track_isrc"),
                "artist_name": variant.get("artist_name"),
                "track_name": variant.get("track_name"),
                "album_name": variant.get("album_name"),
            }
            record["track"] = variant
            analysis, at = get_analysis(variant)
            telemetry["calls"].append({"step": "variant_analysis", **at})
            record["analysis"] = analysis
            if with_lyrics:
                lyrics, lt = get_lyrics(variant)
                telemetry["calls"].append({"step": "variant_lyrics", **lt})
                record["lyrics"] = lyrics

    _write(out_path, record)
    return record, _summarize(record)


def _write(path: Path, record: dict) -> None:
    with open(path, "w") as f:
        json.dump(record, f, indent=2, ensure_ascii=False)


def _summarize(record: dict) -> dict:
    """Compact status for the run report."""
    track = record.get("track") or {}
    lyrics = record.get("lyrics") or {}
    body = (lyrics.get("lyrics_body") or "").strip()
    return {
        "slug": record.get("slug"),
        "resolved": bool(track),
        "track_name": track.get("track_name", ""),
        "artist_name": track.get("artist_name", ""),
        "commontrack_id": track.get("commontrack_id"),
        "has_lyrics_analysis_flag": track.get("has_lyrics_analysis"),
        "analysis": "yes" if record.get("analysis") else "no",
        "lyrics_chars": len(body),
        "lyrics_restricted": bool(lyrics) and not body,
    }


# ── CLI ────────────────────────────────────────────────────────────────────


def main() -> int:
    if not API_KEY:
        print(
            "ERROR: MUSIXMATCH_API_KEY is not set. "
            "Copy .env.example to .env and add your key.",
            file=sys.stderr,
        )
        return 2

    ap = argparse.ArgumentParser(description="Fetch Musixmatch test fixtures.")
    ap.add_argument("--force", action="store_true", help="Ignore cache; re-fetch.")
    ap.add_argument(
        "--with-lyrics",
        dest="with_lyrics",
        action="store_true",
        default=True,
        help="Store lyrics text (default).",
    )
    ap.add_argument(
        "--no-lyrics",
        dest="with_lyrics",
        action="store_false",
        help="Skip the lyrics call; store track + analysis only.",
    )
    ap.add_argument(
        "--track",
        nargs=2,
        metavar=("ARTIST", "TITLE"),
        help="Fetch a single track instead of the default corpus.",
    )
    args = ap.parse_args()

    if args.track:
        artist, title = args.track
        slug = _slugify(f"{artist} {title}")
        corpus = [(artist, title, slug)]
    else:
        corpus = DEFAULT_CORPUS

    print(f"Musixmatch fetcher — {API_BASE}")
    print(f"  output dir: {OUT_DIR}")
    print(f"  corpus: {len(corpus)} track(s) | lyrics: {'on' if args.with_lyrics else 'off'}\n")

    summaries = []
    for artist, title, slug in corpus:
        print(f"→ {artist} — {title}")
        record, summary = fetch_one(
            artist, title, slug, with_lyrics=args.with_lyrics, force=args.force
        )
        summaries.append(summary)
        _print_summary(summary, record.get("telemetry", {}))
        time.sleep(0.4)  # be polite between tracks

    # Final table
    print("\n" + "=" * 78)
    print(f"{'track':42} {'analysis':9} {'lyrics':14} {'commontrack_id'}")
    print("-" * 78)
    for s in summaries:
        label = f"{s['artist_name']} — {s['track_name']}"[:40] or (s["slug"] or "")
        lyr = "restricted" if s["lyrics_restricted"] else f"{s['lyrics_chars']} chars"
        print(f"{label:42} {s['analysis']:9} {lyr:14} {s['commontrack_id'] or '-'}")
    print("=" * 78)
    resolved = sum(s["resolved"] for s in summaries)
    print(f"Done. {resolved}/{len(summaries)} resolved.")
    return 0


def _print_summary(s: dict, telemetry: dict) -> None:
    if telemetry.get("action") == "cache_hit":
        print("   cached")
        return
    if not s["resolved"]:
        print("   ✗ no match")
        return
    print(f"   ✓ matched: {s['artist_name']} — {s['track_name']}")
    print(f"     has_lyrics_analysis={s['has_lyrics_analysis_flag']} | commontrack_id={s['commontrack_id']}")
    for c in telemetry.get("calls", []):
        attempts = c.get("attempts", [])
        if attempts:
            chain = " -> ".join(f"{a['id']}={a.get('status_code')}" for a in attempts)
            line = f"     {c['step']:8} {chain}"
            if c.get("resolved_with"):
                line += f"  ✓ via {c['resolved_with']}"
            elif c.get("hint"):
                line += f"  '{c['hint']}'"
        else:
            line = f"     {c['step']:8} status={c.get('status_code')}"
            if c.get("hint"):
                line += f"  '{c['hint']}'"
        print(line)


def _slugify(text: str) -> str:
    keep = []
    for ch in text.lower():
        if ch.isalnum():
            keep.append(ch)
        elif ch in (" ", "-", "_"):
            keep.append("_")
    slug = "".join(keep)
    while "__" in slug:
        slug = slug.replace("__", "_")
    return slug.strip("_") or "track"


if __name__ == "__main__":
    raise SystemExit(main())
