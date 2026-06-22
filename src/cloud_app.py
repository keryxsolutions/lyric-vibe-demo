"""
LyricVibe Cloud Classify Proxy (FastAPI) — spec §3 (SPEC-7).

Holds the Musixmatch API key (the only place it lives). Resolves identity
(matcher §4 + variant recovery ID-2) and classifies (§6), caching DERIVED
metadata in the server DB. Receives **metadata only** (artist/title/isrc/
commontrack_id/variant_kind) — NEVER files or audio. Returns derived tags
(vibes, explicit_level, faith, ``[LV:]`` string) + match info.

The local pywebview app (and the judge-facing Replit UI) call this. The local
app then writes the ``[LV:]`` block to the local file via mutagen; the cloud
never touches files.

Run:
    .venv/bin/uvicorn src.cloud_app:app --reload --port 8000
"""

from __future__ import annotations

import hmac
import json
import os
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import server_db  # noqa: E402
from classifier import classify  # noqa: E402
from fetch_musixmatch import (  # noqa: E402
    API_BASE,
    API_KEY,
    _best_search_variant,
    get_analysis,
    get_lyrics,
    get_translation,
    match_track,
    search_tracks_with_analysis,
)
import charts_loader  # noqa: E402

# Env-overridable so tests can point at a non-existent seed and skip startup
# seeding of demo data.
SEED_PATH = Path(os.getenv("LYRICVIBE_SEED_PATH")
                 or (Path(__file__).resolve().parent.parent / "test_data" / "demo_seed.json"))

app = FastAPI(title="LyricVibe Cloud Proxy", version="0.1")
# MVP: permissive CORS (UI may be served from another origin: Replit or localhost).
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Rolling file logger (C3): the cloud proxy configures its OWN logger writing to
# lyricvibe_cloud.log (separate from the local app's lyricvibe.log to avoid
# cross-process rotation races). NOTE: the cloud proxy must NEVER expose a log
# route — its logs stay internal (P0 security, negative contract-tested).
from _logging_util import setup_logging as _setup_logging  # noqa: E402

logger = _setup_logging(filename="lyricvibe_cloud.log", logger_name="lyricvibe_cloud")

# Shared-secret auth gate (P-SEC): every /api/* route except /api/health requires
# an X-LyricVibe-Token header matching LYRICVIBE_API_TOKEN. Fail-closed — if the
# token is unset on the server, protected routes return 401, so the proxy is
# never silently open to the internet (anonymous callers can't burn Musixmatch
# quota). /api/health + OPTIONS preflight stay open for liveness / CORS. The
# Musixmatch key itself is never in any response.
_CLOUD_TOKEN = os.getenv("LYRICVIBE_API_TOKEN", "").strip()
if not _CLOUD_TOKEN:
    _msg = ("LYRICVIBE_API_TOKEN is not set — all /api/* routes (except "
            "/api/health) will return 401. Set it in Replit Secrets.")
    logger.warning(_msg)
    # Also surface on the Console (the logger has propagate=False, so without this
    # a forgotten Secret is invisible until someone reads the log file).
    print(f"[lyricvibe_cloud] WARNING: {_msg}", file=sys.stderr)


@app.middleware("http")
async def _require_cloud_token(request: Request, call_next):
    path = request.url.path
    if (path == "/api/health" or not path.startswith("/api/")
            or request.method == "OPTIONS"):
        return await call_next(request)
    sent = request.headers.get("X-LyricVibe-Token", "")
    if not _CLOUD_TOKEN or not hmac.compare_digest(sent, _CLOUD_TOKEN):
        return JSONResponse(
            status_code=401,
            content={"detail": (
                "Unauthorized: missing or invalid X-LyricVibe-Token header. "
                "Configure LYRICVIBE_API_TOKEN on the server and send it as the "
                "X-LyricVibe-Token header.")},
        )
    return await call_next(request)

_conn = server_db.connect(os.getenv("SERVER_DB_PATH"))
if SEED_PATH.exists():
    _n_new, _n_upd = server_db.seed_from_file(_conn, SEED_PATH)


@app.get("/")
def _root():
    """Root landing — returns 200 so Replit Autoscale healthchecks (which probe
    ``/``) pass. Holds no sensitive data; the token gate leaves non-/api/ paths
    open, same as /api/health."""
    return {"service": "lyricvibe-cloud", "status": "ok",
            "health": "/api/health", "docs": "/docs"}


class AddRequest(BaseModel):
    artist: Optional[str] = None
    title: Optional[str] = None
    isrc: Optional[str] = None
    commontrack_id: Optional[int] = None  # if the local app already knows it → pure cache hit
    variant_kind: Optional[str] = None     # 'clean' triggers the §6.7 clean-adjustment


# Distinct outcome surfaced to the UI when identity resolves but the matched
# recording carries no lyrics/analysis (has_lyrics=0). This is NOT a no_match —
# the identity is known; we just can't classify it. The UI shows a "needs
# review" affordance instead of a "not found" error.
STATUS_MATCHED = "matched"
STATUS_MATCHED_NO_ANALYSIS = "matched_no_analysis"
MSG_NO_ANALYSIS = (
    "Identity matched, but no lyrics analysis is available for this recording — "
    "needs review."
)


def _lv_block(vibes: list[str]) -> str:
    return f"[LV: {' | '.join(vibes)}]" if vibes else "[LV: ]"


def _normalize_query(text: Optional[str]) -> str:
    """Normalize an artist/title for the attempted-name echo on a no-match.

    The matcher itself queries Musixmatch verbatim and compares candidates via
    ``casefold()`` (see fetch_musixmatch._best_search_variant); there is no
    shared named normalization in the matcher. This is the canonical
    attempted-name form we echo back to the UI: lowercased, trimmed,
    whitespace-collapsed, and punctuation-stripped. Simple + deterministic so
    the UI can show 'what we tried' without leaking Musixmatch-licensed content.
    Empty/None → ``""``."""
    if not text:
        return ""
    s = str(text).casefold().strip()
    s = "".join(ch if (ch.isalnum() or ch.isspace()) else " " for ch in s)
    return " ".join(s.split())


def _resolution_status(derived: dict) -> tuple[str, Optional[str]]:
    """Distinguish 'matched + analyzed' from 'matched but no analysis'.

    ``_derived_from_classification`` records ``analysis_missing`` in ``reasons``
    (and ``explicit_level == 'Not Analyzed'``) when the matched/recovered
    recording had no analysis (has_lyrics=0 trap). Surface that as a distinct
    needs-review status rather than letting the caller treat it like no_match."""
    if "analysis_missing" in (derived.get("reasons") or []):
        return STATUS_MATCHED_NO_ANALYSIS, MSG_NO_ANALYSIS
    return STATUS_MATCHED, None


def _best_cover_url(track: Optional[dict]) -> Optional[str]:
    """Largest available Musixmatch album cover URL on the matched track
    (Stream C). ``matcher.track.get`` returns ``album_coverart_{100x100,
    350x350,500x500,800x800}`` free with the match — pick the biggest present.
    Licensing: local-only display caching (user-confirmed)."""
    t = track or {}
    for size in ("800x800", "500x500", "350x350", "100x100"):
        url = t.get(f"album_coverart_{size}")
        if url:
            return url
    return None


def _match_info(track: Optional[dict], variant_recovered: bool,
                isrc_resolved: bool = False) -> dict:
    t = track or {}
    has_lyrics = t.get("has_lyrics")
    # Banding (§4): an ISRC-resolved match is an Exact-ID hit — the authoritative
    # 1:1 identity key. Musixmatch returns confidence=None for ISRC lookups, so it
    # must AUTO-ACCEPT on identity rather than being mis-banded as low-confidence
    # (docs/research/matcher_corpus.md). Otherwise fall back to the provisional
    # has_lyrics heuristic (ratified gate: `b_pool_edit_aware`).
    if isrc_resolved or has_lyrics == 1:
        band = "auto_accept"
    else:
        band = "review"
    return {
        "commontrack_id": t.get("commontrack_id"),
        "track_id": t.get("track_id"),
        "matched_artist": t.get("artist_name"),
        "matched_title": t.get("track_name"),
        "has_lyrics": has_lyrics,
        "variant_recovered": variant_recovered,
        "isrc_resolved": isrc_resolved,
        "confidence_band": band,
        # F4 (Pass 6 §ISRC-but-no-lyrics): surface the available fields so a
        # matched_no_analysis track can render identity + popularity (Musixmatch
        # track_rating, 1–100) instead of a bare no-match dash. Additive on every
        # match outcome; consumed by the UI's needs-analysis Track Match branch.
        "isrc": t.get("track_isrc"),
        "track_rating": t.get("track_rating"),
        # Stream C: largest available album cover URL for art-less tracks.
        # Additive to the match block; lives ONLY in the response payload
        # (server_db.put stores `derived`, not `match`), so the cloud corpus
        # never persists a cover URL — spec §10 stays clean.
        "cover_url": _best_cover_url(track),
    }


# ── Variant-aware matcher (#14) + Clean-pool override (#16) ──────────────────
# Musixmatch `matcher.track.get` is fuzzy and routinely resolves a DJ-pool file
# to the WRONG recording variant — a named remix the file doesn't name
# ("beautiful people" → "(miss monique extended remix)"), a label cut for a
# DJ-pool file ("all night (mmp intro edit)" → "(radio edit)"), or a *different*
# remix ("american boy [bvrnout remix]" → "(ts7 remix radio edit)"). The helpers
# below re-rank the catalog candidates so the matched variant matches the FILE.
#
# Three marker families (docs/issues_8.md + Stream A brief):
#   • DJ-POOL — intro edit / mmp intro edit / intro / quickhitter / clean /
#     super clean: DJ-tool edits that keep the recording intact. A file carrying
#     ONLY these resolves to the CANONICAL (no-remix) candidate, never a
#     remix/extended one.
#   • LABEL — extended mix / radio edit: legitimate label cuts. Prefer the
#     candidate carrying the SAME marker.
#   • NAMED REMIX — a specific remixer (bvrnout, miss monique, ts7): match ONLY
#     if the file names the same remixer; else fall back to canonical, never a
#     different named remix.

_VARIANT_GROUP_RE = re.compile(r"[\(\[][^\)\]]*[\)\]]")

# Generic remix/version descriptors (NOT a remixer proper noun). Stripped when
# extracting the named remixer from a "(X remix)" group, so "(extended mix)" and
# "(radio edit)" are NOT named remixes but "(miss monique extended remix)" is.
_GENERIC_REMIX_WORDS = {
    "clean", "dirty", "explicit", "super", "extended", "radio", "edit", "mix",
    "version", "original", "main", "intro", "outro", "club", "dub", "vocal",
    "instrumental", "acapella", "acoustic", "live", "mono", "stereo", "master",
    "remix", "rework", "bootleg", "vip", "mashup", "refix", "redrum", "flip",
    "feat", "ft", "featuring", "vs", "pres", "presents", "the", "and", "of",
    "full", "short", "preview", "snip", "n",
}

# A parenthetical/bracketed group denotes a NAMED remix only if it carries a
# STRONG remix keyword. 'mix'/'edit'/'version' are deliberately excluded — they
# appear in DJ-pool / label markers ('intro edit', 'extended mix', 'radio edit')
# and would otherwise turn a pool prefix like 'mmp' ('mmp intro edit') into a
# false named remixer.
_REMIX_KEYWORDS = {
    "remix", "rework", "bootleg", "vip", "mashup", "refix", "redrum", "flip",
}

# DJ-pool structural markers (rule b). 'intro edit' also covers 'mmp intro edit'.
_DJ_POOL_STRUCT = [
    ("intro_edit", re.compile(r"\bintro\s+edit\b")),
    ("intro", re.compile(r"\bintro\b")),
    ("quickhitter", re.compile(r"\bquick\s*hitter\b|\bquickhitter\b")),
]

# Label-provided variant markers (rule a).
_LABEL_MARKERS = [
    ("extended_mix", re.compile(r"\bextended(?:\s+mix)?\b")),
    ("radio_edit", re.compile(r"\bradio(?:\s+edit)?\b")),
]

# Substantively-different RECORDING markers (re-performed), penalized when the
# candidate carries one the file doesn't (mirrors eval_matcher_bands'
# _RECORDING_VARIANTS so the re-rank also avoids acoustic/live/dub/club traps).
_RECORDING_MARKERS = (
    "acoustic", "live", "instrumental", "dub", "club", "cover", "tribute",
    "acapella", "unplugged", "demo",
)

_TITLE_STOPWORDS = {
    "the", "and", "of", "from", "with", "for", "you", "your", "that", "this",
    "original", "mix", "edit", "version", "remix", "extended", "radio", "clean",
    "dirty", "explicit", "intro", "main", "feat", "ft", "featuring", "song",
    "a", "an", "n", "x", "vs", "pres", "super",
}


def _ascii_fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


def _extract_named_remix(text: Optional[str]) -> Optional[str]:
    """The named remixer (e.g. 'bvrnout', 'miss monique') in a title, or None.

    A named remix is a parenthetical/bracketed group that contains a remix
    keyword AND a non-generic proper-noun token: '(extended mix)' / '(radio
    edit)' are NOT named remixes; '(miss monique extended remix)' / '(bvrnout
    remix)' are."""
    if not text:
        return None
    h = text.lower()
    # Candidate remix groups: bracketed (…) / […] AND a trailing ' - <variant>'
    # segment. Musixmatch formats variants both ways — '(Bvrnout Remix)' and
    # 'American Boy - TS7 Remix' / 'Do It To It - Tiësto Remix'.
    groups = list(_VARIANT_GROUP_RE.findall(h))
    if " - " in h:
        groups.append("(" + h.rsplit(" - ", 1)[1] + ")")
    for g in groups:
        inner = re.sub(r"[^a-z0-9\s]", " ", _ascii_fold(g.strip("()[] ").lower()))
        words = re.split(r"\s+", inner)
        if not any(w in _REMIX_KEYWORDS for w in words):
            continue
        name = [w for w in words if w and w not in _GENERIC_REMIX_WORDS and not w.isdigit()]
        if name:
            return " ".join(name)
    return None


def classify_title_variant(text: Optional[str]) -> dict:
    """Parse a track TITLE (the file's own title, markers intact) into the variant
    profile the #14 re-ranker scores against.

    {named_remix, dj_pool_markers, label_markers, recording_markers,
     is_dj_pool_only, is_clean_variant, markers}."""
    h = (text or "").lower()
    dj: set[str] = set()
    for label, pat in _DJ_POOL_STRUCT:
        if pat.search(h):
            dj.add(label)
            break
    if re.search(r"\bsuper\s+clean\b", h):
        dj.add("super_clean")
    if re.search(r"(?<!super )\bclean\b", h):
        dj.add("clean")
    lab: set[str] = set()
    for lbl, pat in _LABEL_MARKERS:
        if pat.search(h):
            lab.add(lbl)
            break
    rec = {m for m in _RECORDING_MARKERS if re.search(r"\b" + m + r"\b", h)}
    named = _extract_named_remix(text or "")
    return {
        "named_remix": named,
        "dj_pool_markers": dj,
        "label_markers": lab,
        "recording_markers": rec,
        "is_dj_pool_only": bool(dj) and not named and not lab,
        "is_clean_variant": bool(dj & {"clean", "super_clean"}),
        "markers": sorted(dj | lab | rec | ({named} if named else set())),
    }


def _variant_core(text: str) -> set:
    s = _VARIANT_GROUP_RE.sub(" ", re.sub(r"[^a-z0-9\s]", " ", _ascii_fold((text or "").lower())))
    return {t for t in re.split(r"\s+", s) if len(t) >= 4 and t not in _TITLE_STOPWORDS}


def _artist_tokens(text: str) -> set:
    s = re.sub(r"[^a-z0-9\s]", " ", _ascii_fold((text or "").lower()))
    return {t for t in re.split(r"\s+", s) if len(t) >= 3}


def _same_song(file_title: str, file_artist: str, candidate: dict) -> bool:
    """Same identity? Distinctive core-title token overlap (variant groups
    stripped) AND artist token overlap. Lenient substring fallback for short
    titles with no distinctive tokens."""
    ct = candidate.get("track_name") or ""
    ca = candidate.get("artist_name") or ""
    ft, cts = _variant_core(file_title), _variant_core(ct)
    if ft and cts:
        title_ok = bool(ft & cts)
    else:
        fa = re.sub(r"[^a-z0-9]", "", _ascii_fold((file_title or "").lower()))
        cb = re.sub(r"[^a-z0-9]", "", _ascii_fold(ct.lower()))
        title_ok = bool(fa and cb and (fa in cb or cb in fa))
    return title_ok and bool(_artist_tokens(file_artist) & _artist_tokens(ca))


def _variant_score(file_profile: dict, candidate_title: str, has_analysis: bool) -> tuple[int, str]:
    """Score how well a candidate's variant matches the file's profile. Higher =
    better. Implements rules (a) label / (b) dj-pool / (c) named-remix from the
    Stream A brief, plus a recording-variant guard."""
    cp = classify_title_variant(candidate_title)
    score = 0
    why: list[str] = []

    # (c) Named-remix agreement — only match a remix the file explicitly names.
    if file_profile["named_remix"]:
        if cp["named_remix"] == file_profile["named_remix"]:
            score += 200; why.append("remix_exact")
        elif cp["named_remix"]:
            score -= 2000; why.append("different_remix")
        else:
            score -= 50; why.append("remix_absent")  # canonical fallback if named remix missing
    else:
        if cp["named_remix"]:
            score -= 2000; why.append("unjustified_remix")  # file names no remix
        else:
            score += 60; why.append("canonical")

    # (b) DJ-pool-only file → prefer canonical; penalize label/extended cuts.
    if file_profile["is_dj_pool_only"]:
        if cp["named_remix"]:
            pass  # already vetoed
        elif cp["label_markers"]:
            score -= 120; why.append("djpool_vs_label")
        elif cp["dj_pool_markers"]:
            score += 40; why.append("djpool_same_family")
        else:
            score += 100; why.append("djpool_canonical")
    # (a) Label-bearing file → prefer the same label marker.
    elif file_profile["label_markers"]:
        if cp["label_markers"] & file_profile["label_markers"]:
            score += 120; why.append("label_exact")
        elif cp["label_markers"]:
            score -= 40; why.append("different_label")
        elif not cp["named_remix"]:
            score += 20; why.append("label_canonical_fallback")

    # Recording-variant guard: penalize a substantively different recording
    # (acoustic/live/dub/club/...) the file doesn't claim.
    unjustified = cp["recording_markers"] - file_profile["recording_markers"]
    if unjustified:
        score -= 500; why.append("recording:" + ",".join(sorted(unjustified)))

    if has_analysis:
        score += 30
    return score, "+".join(why) or "neutral"


def _needs_variant_rerank(file_profile: dict, matched_title: str) -> bool:
    """Pull catalog candidates and re-rank when the FILE carries any variant
    marker, OR the matcher returned a NAMED remix (which the file may not have
    asked for — e.g. a plain title matched to '(miss monique extended remix)')."""
    if (file_profile["named_remix"] or file_profile["dj_pool_markers"]
            or file_profile["label_markers"]):
        return True
    return _extract_named_remix(matched_title or "") is not None


def _cid(track: dict):
    return track.get("commontrack_id") or track.get("track_id") or id(track)


def _pick_variant_candidate(file_profile: dict, artist: str, file_title: str,
                            matched: dict, candidates: list) -> Optional[dict]:
    """Variant-aware re-rank (#14). Score the matched recording + same-song
    catalog candidates and return the best ONLY if it beats the matched
    recording (else None → keep the match)."""
    pool: list[dict] = []
    seen: set = set()
    for c in [matched] + list(candidates or []):
        cid = _cid(c)
        if cid in seen or not _same_song(file_title, artist, c):
            continue
        seen.add(cid)
        pool.append(c)
    if not pool:
        return None
    scored = [
        (*_variant_score(file_profile, c.get("track_name") or "",
                         bool(c.get("has_lyrics") == 1 or c.get("has_lyrics_analysis") == 1)), c)
        for c in pool
    ]
    scored.sort(key=lambda t: (t[0], int(t[2].get("track_rating") or 0)), reverse=True)
    top_score, why, top = scored[0]
    if _cid(top) == _cid(matched):
        return None
    matched_score = next(s for s, _, c in scored if _cid(c) == _cid(matched))
    if top_score > matched_score:
        logger.info("variant rerank: %r -> %r (%s)",
                    matched.get("track_name"), top.get("track_name"), why)
        return top
    return None


def _file_is_clean_pool(title: Optional[str], variant_kind: Optional[str]) -> bool:
    """True if the FILE is a DJ-pool Clean / Super Clean variant — either the
    local app flagged it (variant_kind='clean') or the title carries a clean/
    super-clean marker (local_app's _detect_markers misses super-clean)."""
    if variant_kind == "clean":
        return True
    return classify_title_variant(title or "")["is_clean_variant"]


def _search_variant_pool(artist: str, title: str) -> list:
    """Broader catalog search for the #14 variant re-rank: ``track.search`` with
    ``f_has_lyrics=1`` only. The pipeline's ``search_tracks_with_analysis`` adds
    ``f_has_lyrics_analysis=1``, which is far too restrictive — it returns ~0
    candidates for most tracks, leaving the re-ranker nothing to choose from.
    Returns up to 20 candidates; ``_pick_variant_candidate`` filters to same-song
    and ``get_analysis`` confirms analyzability before any switch. Returns [] on
    any failure or missing key (keeps the unit tests deterministic / offline)."""
    if not API_KEY:
        return []
    # Search on the CORE title (variant markers stripped) — track.search is strict
    # and returns ~0 when q_track carries '(intro edit)' / '[bvrnout remix]'.
    core = _VARIANT_GROUP_RE.sub(" ", title or "")
    if " - " in core:
        core = core.rsplit(" - ", 1)[0]
    q_track = " ".join(core.split()) or title
    qs = urllib.parse.urlencode({"q_artist": artist, "q_track": q_track,
                                 "f_has_lyrics": 1, "page_size": 20, "apikey": API_KEY})
    url = f"{API_BASE}/ws/1.1/track.search?{qs}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "LyricVibe/0.1"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode("utf-8")).get("message", {}).get("body")
        return [i["track"] for i in (body or {}).get("track_list", []) if i.get("track")]
    except Exception as e:
        logger.warning("variant pool search failed for %r / %r: %r", artist, title, e)
        return []


def _resolve_with_analysis(artist: str, title: str,
                           isrc: Optional[str] = None) -> tuple[Optional[dict], Optional[dict], bool]:
    """Resolve artist+title (+ISRC when available) to a track + its analysis,
    applying the ID-2 variant recovery used by ``/api/add`` AND the #14
    variant-aware candidate re-rank. Returns (track, analysis, variant_recovered).

    #14: when the FILE carries DJ-pool / label / named-remix markers — or the
    matcher returned a NAMED remix the file doesn't name — re-rank the catalog
    candidates so the matched variant matches the FILE's variant (canonical for a
    DJ-pool intro edit; the named remix only if the file names it; never a
    *different* named remix). Shared by add (classify) and detail (display) so
    both pick the right variant. ISRC, when present, is forwarded as the
    authoritative identity key."""
    track, _ = match_track(artist, title, isrc)
    if not track:
        return None, None, False
    analysis, _ = get_analysis(track)
    file_profile = classify_title_variant(title)

    # #14 variant-aware re-rank.
    if _needs_variant_rerank(file_profile, track.get("track_name") or ""):
        cands = _search_variant_pool(artist, title)
        best = _pick_variant_candidate(file_profile, artist, title, track, cands)
        if best is not None and _cid(best) != _cid(track):
            a2, _ = get_analysis(best)
            if a2:
                return best, a2, True

    if analysis:
        return track, analysis, False

    # has_lyrics=0 trap (ID-2): recover an analyzable canonical variant.
    cands, _ = search_tracks_with_analysis(artist, title)
    variant = _best_search_variant(artist, title, cands or [])
    if variant:
        a2, _ = get_analysis(variant)
        if a2:
            return variant, a2, True
    return track, analysis, False


def _derived_from_classification(track: dict, analysis: Optional[dict],
                                 variant_kind: Optional[str],
                                 file_clean_pool: bool = False) -> dict:
    cid = track.get("commontrack_id")
    vk = "clean" if variant_kind == "clean" else None
    if not analysis:
        return {
            "commontrack_id": cid, "variant_kind": vk or "original",
            "isrc": track.get("track_isrc"), "artist": track.get("artist_name"),
            "title": track.get("track_name"), "track_rating": track.get("track_rating"),
            "explicit_level": "Not Analyzed", "faith": [], "vibes": [], "atomic_tags": [],
            "lv_block": "[LV: ]", "reasons": ["analysis_missing"], "rating_audience": None,
            "referenced_religions": [], "moods": [], "themes": [], "lyric_variant_kind": vk,
        }
    c = classify(analysis, track=track, lyric_variant_kind=vk)
    # #16: a DJ-pool Clean / Super Clean file is clean by construction — the pool
    # muted the explicit words. Force the explicit level to Clean regardless of
    # what the matched ORIGINAL recording's analysis reported. (If the matched
    # variant was itself clean, the analysis is already Clean — no-op.)
    explicit_level = c.explicit_level
    reasons = list(c.reasons)
    if file_clean_pool and explicit_level in ("Explicit", "Moderate", "Mild", "Uncertain", "Clean"):
        explicit_level = "Clean"
        reasons.append("clean_pool_override")
    vibes = [v["label"] for v in c.vibes if v["matched"]]
    # Mood/theme LABEL arrays (spec §10: derived labels may persist; the raw
    # analysis object stays session-only). Mirror _detail_subset: moods come
    # from analysis.moods.main_moods; themes from analysis.themes.main_themes
    # label only (lyric quotes dropped) — local_db.upsert stores these via the
    # moods_json/themes_json columns (C-DB).
    moods_block = analysis.get("moods") or {}
    themes_block = analysis.get("themes") or {}
    mood_labels = list(moods_block.get("main_moods") or [])
    theme_labels = []
    for th in themes_block.get("main_themes") or []:
        if isinstance(th, dict) and th.get("theme"):
            theme_labels.append(th["theme"])
        elif isinstance(th, str):
            theme_labels.append(th)
    return {
        "commontrack_id": cid, "variant_kind": vk or "original",
        "isrc": track.get("track_isrc"), "artist": track.get("artist_name"),
        "title": track.get("track_name"), "track_rating": track.get("track_rating"),
        "explicit_level": explicit_level, "faith": c.faith, "vibes": vibes,
        "atomic_tags": c.atomic_tags, "lv_block": _lv_block(vibes), "reasons": reasons,
        "rating_audience": (analysis.get("rating") or {}).get("audience"),
        "referenced_religions": (analysis.get("religion") or {}).get("referenced_religions") or [],
        "moods": mood_labels, "themes": theme_labels,
        "lyric_variant_kind": vk,
    }


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "musixmatch_key_configured": bool(API_KEY),
        "corpus_size": len(server_db.list_tracks(_conn)),
        # Drives UI capability gating. Cloud never writes [LV:] and never opens
        # a file dialog — that's the local pywebview app's job.
        "mode": "cloud",
        "capabilities": {"writeback": False, "fileDialog": False},
    }


@app.get("/api/library")
def library() -> dict:
    """The shared derived-metadata corpus — populates the UI's vibe lists."""
    return {"tracks": server_db.list_tracks(_conn)}


@app.get("/api/charts")
def charts() -> dict:
    """Discover-tab chart fixtures (real ISRCs/commontrack_ids where the source
    carries them). Pure file reads — no Musixmatch calls, no key needed."""
    return charts_loader.load()


def _detail_subset(analysis: Optional[dict], track: Optional[dict]) -> dict:
    """Spec §10 display-only subset of a live analysis. NEVER persisted to the
    server DB. Drops Musixmatch-licensed content: every ``*.description`` prose,
    lyric ``quotes`` embedded in themes, raw moderation model scores
    (``moderation.categories[].score``), and raw ``explicitness.explicit_expressions``
    (whose ``text`` is the actual explicit word) — those are already collapsed
    into the derived ``explicit_level`` by the classifier. Keeps short factual
    tokens + the derived signals."""
    if not analysis:
        return {}
    moods = analysis.get("moods") or {}
    themes_block = analysis.get("themes") or {}
    religion = analysis.get("religion") or {}
    rating = analysis.get("rating") or {}
    meaning = analysis.get("meaning") or {}
    moderation = analysis.get("moderation") or {}
    t = track or {}
    # Themes arrive as [{theme, quotes:[…lyric snippets…]}] — keep only the label.
    theme_labels = []
    for th in themes_block.get("main_themes") or []:
        if isinstance(th, dict) and th.get("theme"):
            theme_labels.append(th["theme"])
        elif isinstance(th, str):
            theme_labels.append(th)
    return {
        "mood": ", ".join(moods.get("main_moods") or []) or None,
        "themes": theme_labels,
        "language": t.get("track_language") or None,  # from the matched track, not analysis
        "moderation": "Needs review" if moderation.get("needs_moderation") else "Low risk",
        "explicitness": rating.get("audience") or None,
        "meaning": meaning.get("explanation") or None,
        "rating": {"audience": rating.get("audience")},
        "referenced_religions": religion.get("referenced_religions") or [],
    }


@app.get("/api/detail")
def detail(commontrack_id: Optional[int] = None,
           artist: Optional[str] = None, title: Optional[str] = None) -> dict:
    """Live analysis subset for the detail pane.

    Spec §10: fetched live, session-only — this endpoint NEVER calls
    ``server_db.put``. Resolve via the matcher (commontrack_id preferred, else
    artist+title), fetch analysis, return only the display whitelist.
    """
    track = None
    if not (artist and title):
        raise HTTPException(400, "Provide artist+title (commontrack_id alone is not "
                                 "resolvable to analysis here).")
    track, analysis, _recovered = _resolve_with_analysis(artist, title)
    if not track:
        raise HTTPException(404, "no_match")
    if not analysis:
        raise HTTPException(502, "analysis unavailable")
    return {"commontrack_id": track.get("commontrack_id"),
            "track_id": track.get("track_id"),
            "detail": _detail_subset(analysis, track)}


@app.get("/api/lyrics")
def lyrics(commontrack_id: Optional[int] = None,
           artist: Optional[str] = None, title: Optional[str] = None) -> dict:
    """Live lyrics review text, fetched session-only for display (§10).

    NEVER persisted, exported, searched, sent to an AI/LLM, or written to the
    server DB. This endpoint intentionally does not call ``server_db.put`` or
    ``server_db.increment_served``.
    """
    if not API_KEY:
        raise HTTPException(503, "MUSIXMATCH_API_KEY not configured on the server")
    if not (artist and title):
        raise HTTPException(400, "Provide artist+title")
    track, _ = match_track(artist, title)
    if not track:
        raise HTTPException(404, "no_match")
    lyric_obj, _telemetry = get_lyrics(track)
    body = (lyric_obj or {}).get("lyrics_body") if lyric_obj else None
    text = body.strip() if isinstance(body, str) else None
    language = (lyric_obj or {}).get("lyrics_language") if lyric_obj else None
    if not text:
        return {"lyrics": None, "language": language or None, "reason": "no_lyrics"}
    return {"lyrics": text, "language": language or None, "reason": None}


@app.get("/api/lyrics/translation")
def lyrics_translation(artist: Optional[str] = None, title: Optional[str] = None,
                       lang: str = "en") -> dict:
    """Live line-aligned translation, session-only for display (§10).

    Returns an English (or ``lang``) line-aligned translation of the track's
    lyrics. NEVER persisted, exported, searched, or sent to an AI/LLM — mirrors
    ``/api/lyrics`` compliance: no ``server_db`` writes.

    A same-language request (e.g. ``lang=en`` on an English-declared record) is
    a silent no-op: Musixmatch returns 200 with an empty translation, so
    ``available`` will be ``False``. The UI should only offer this for
    non-English tracks.
    """
    if not API_KEY:
        raise HTTPException(503, "MUSIXMATCH_API_KEY not configured on the server")
    if not (artist and title):
        raise HTTPException(400, "Provide artist+title")
    track, _ = match_track(artist, title)
    if not track:
        raise HTTPException(404, "no_match")
    lyric_obj, _telemetry = get_translation(track, (lang or "en")[:2])
    translated = (lyric_obj or {}).get("lyrics_translated") if lyric_obj else None
    text = ""
    if isinstance(translated, dict):
        text = (translated.get("lyrics_body") or "").strip()
    return {"translation": text or None, "language": (lang or "en")[:2],
            "available": bool(text)}


@app.post("/api/classify")
def classify_meta(req: AddRequest) -> dict:
    """Metadata-only classify (alias of ``/api/add``). Used by chart-seed
    tap-to-classify and the cloud-served intake where there is no local file —
    identical to ``/api/add`` on the cloud since it already takes metadata only."""
    return add(req)


@app.post("/api/add")
def add(req: AddRequest) -> dict:
    vk = req.variant_kind
    # #16: a DJ-pool Clean / Super Clean file is clean by construction. Normalize
    # the cache + classifier variant to "clean" so it caches distinctly from the
    # explicit original AND word-level signals are cleared; the post-classify
    # override in _derived_from_classification then forces explicit_level="Clean".
    file_clean_pool = _file_is_clean_pool(req.title, vk)
    if file_clean_pool and vk != "clean":
        vk = "clean"

    # 1. Fast cache path — if the caller knows the commontrack_id, serve from the
    #    corpus with zero Musixmatch calls.
    if req.commontrack_id is not None:
        cached = server_db.get(_conn, req.commontrack_id, vk)
        if cached:
            server_db.increment_served(_conn, req.commontrack_id, vk)
            status, message = _resolution_status(cached)
            return {**cached, "cached": True, "source": "cache", "matched": True,
                    "status": status, "message": message,
                    "match": {"commontrack_id": req.commontrack_id, "source": "cache",
                              "status": status, "message": message}}

    if not API_KEY:
        raise HTTPException(503, "MUSIXMATCH_API_KEY not configured on the server")

    if not (req.artist and req.title) and req.commontrack_id is None and not req.isrc:
        raise HTTPException(400, "Provide artist+title, commontrack_id, or isrc")

    # 2-3. Resolve via matcher (§4, ISRC-priority) + analysis with ID-2 variant
    #       recovery. ISRC is the authoritative identity key — forward it.
    track, analysis, variant_recovered = _resolve_with_analysis(
        req.artist or "", req.title or "", req.isrc)
    if not track:
        # Genuine 'identity not found' — distinct from the matched/no-analysis case.
        # Echo the attempted (normalized) query so the UI can show "what we tried"
        # rather than a bare dash. Omitted for the commontrack_id direct-lookup
        # cache path above (that branch returns its own match block, no `attempted`).
        return {"matched": False, "reason": "no_match",
                "query": {"artist": req.artist, "title": req.title, "isrc": req.isrc},
                "match": {"status": "no_match", "attempted": {
                    "artist": req.artist, "title": req.title,
                    "normalized_artist": _normalize_query(req.artist),
                    "normalized_title": _normalize_query(req.title)}}}

    # An ISRC-resolved hit is an Exact-ID match (auto-accept even if confidence is
    # None); see `_match_info`.
    isrc_resolved = bool(req.isrc) and track is not None
    cid = track.get("commontrack_id")

    # 4. Cache check by the resolved id (another user may have classified it).
    cached = server_db.get(_conn, cid, vk) if cid is not None else None
    if cached:
        server_db.increment_served(_conn, cid, vk)
        status, message = _resolution_status(cached)
        return {**cached, "cached": True, "source": "corpus", "matched": True,
                "status": status, "message": message,
                "match": {**_match_info(track, variant_recovered, isrc_resolved),
                          "status": status, "message": message}}

    # 5. Classify + store the derived result.
    derived = _derived_from_classification(track, analysis, vk,
                                           file_clean_pool=file_clean_pool)
    # Identity resolved. If the matched recording has no analysis (has_lyrics=0
    # trap), route to a distinct 'matched, no analysis / needs review' status —
    # NOT no_match.
    status, message = _resolution_status(derived)
    if cid is not None:
        server_db.put(_conn, derived)
    return {**derived, "cached": False, "source": "live", "matched": True,
            "status": status, "message": message,
            "match": {**_match_info(track, variant_recovered, isrc_resolved),
                      "status": status, "message": message}}
