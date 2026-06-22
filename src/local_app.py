"""
LyricVibe local runtime (Phase 2b).

A pywebview desktop app: an invisible localhost FastAPI server (file I/O via
mutagen + Local DB + cloud client) that hosts the UI in an embedded OS webview.
**Files NEVER leave the machine** — only metadata is read locally and sent to the
cloud classify-proxy; the ``[LV:]`` block is written back to the local file.

Cloud ↔ local stays a clean HTTP/JSON boundary, so v2's Swift local app can swap
in here unchanged.

Run (opens a desktop window):
    .venv/bin/python src/local_app.py
Set LYRICVIBE_CLOUD_URL to point at the deployed proxy (default localhost:8000).
"""

from __future__ import annotations

import atexit
import csv
import io
import os
import json
import queue
import shutil
import sys
import hashlib
import threading
import time
from pathlib import Path
from typing import Any, Optional

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import local_db  # noqa: E402
import metadata_writeback as wb  # noqa: E402
from mutagen import File as MutagenFile  # noqa: E402
from build_matcher_corpus import _detect_markers, _parse_filename, _read_tags  # noqa: E402
from _logging_util import (  # noqa: E402  (C3: rolling file logging + sanitizer)
    LOG_PATH,
    sanitize_log_line,
    setup_logging,
)

# Rolling file logger (C3): captures previously-swallowed errors with context.
# The LOCAL process surfaces a sanitized tail via GET /api/logs; the cloud proxy
# configures its own logger but never exposes a log route (P0 security).
logger = setup_logging()

def _resource_root() -> Path:
    """Repo root in dev; bundled-resources root when frozen.

    PyInstaller sets ``sys._MEIPASS`` to the dir holding --add-data files; py2app
    places them in ``Contents/Resources`` (two levels up from the executable). The
    UI HTML, assets, and chart fixtures resolve relative to this so they work
    inside the .app bundle. No-op in dev (same __file__-based root as before).
    """
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent.parent / "Resources"
    return Path(__file__).resolve().parent.parent


REPO = _resource_root()
# Bundled cloud config (ships at Resources/cloud.conf so a double-clicked build
# connects to the live cloud out of the box). Real env vars always win; this only
# supplies defaults. No-op in dev (no cloud.conf at the repo root).
_cloud_conf = REPO / "cloud.conf"
if _cloud_conf.exists():
    for _line in _cloud_conf.read_text().splitlines():
        _line = _line.strip()
        if not _line or _line.startswith("#") or "=" not in _line:
            continue
        _k, _, _v = _line.partition("=")
        os.environ.setdefault(_k.strip(), _v.strip())
# Load .env (LYRICVIBE_CLOUD_URL, LYRICVIBE_API_TOKEN, …) so the desktop app
# honors it the same way the fetch_* CLI tools do. No-op if dotenv is missing.
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

CLOUD_URL = os.getenv("LYRICVIBE_CLOUD_URL", "http://127.0.0.1:8000")
# Shared-secret sent as X-LyricVibe-Token on every cloud call; must match the
# cloud's LYRICVIBE_API_TOKEN (Replit Secret). Empty header set when unset.
CLOUD_TOKEN = os.getenv("LYRICVIBE_API_TOKEN", "").strip()
CLOUD_HEADERS = {"X-LyricVibe-Token": CLOUD_TOKEN} if CLOUD_TOKEN else {}
UI_PATH = REPO / "prototypes" / "musicathon_mvp_ui.html"
ASSETS_DIR = REPO / "assets"
APP_ICON_PATH = ASSETS_DIR / "icons" / "app-icon-512.png"
SUPPORTED_AUDIO_SUFFIXES = {".mp3", ".m4a", ".aac", ".mp4", ".flac", ".wav", ".ogg", ".aiff", ".aif"}

app = FastAPI(title="LyricVibe Local")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
if ASSETS_DIR.exists():
    app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")


class WritebackQueue:
    """Per-track debounced, coalesced metadata file-write queue (C-WRITEBACK).

    A ``rating`` edit schedules a debounced write: multiple edits to the same
    ``file_path`` within ``debounce_s`` collapse into ONE mutagen write. Writes
    run on ``threading.Timer`` worker threads — never the caller/UI thread — so
    the FastAPI handler returns immediately after the synchronous DB write.
    ``flush()`` drains every pending write synchronously and is registered with
    ``atexit`` so no debounced write is lost on early process exit.

    Per-track success/failure state is queryable via ``status()`` and surfaced
    back through ``update_track_metadata``'s return; a failed write is retried on
    the next edit to that track (each schedule re-attempts the write).
    """

    def __init__(self, writer, debounce_s: float = 1.5):
        self._writer = writer
        self._debounce_s = debounce_s
        self._lock = threading.RLock()
        self._timers = {}    # file_path -> threading.Timer
        self._pending = {}   # file_path -> {"stars": int}
        self._state = {}     # file_path -> {"status","error","stars"}
        self._counts = {}    # file_path -> int write attempts (for tests)

    def schedule_rating(self, file_path: str, stars: int) -> None:
        with self._lock:
            self._pending[file_path] = {"stars": int(stars)}
            old = self._timers.pop(file_path, None)
            if old is not None:
                old.cancel()
            timer = threading.Timer(self._debounce_s, self._flush_one, args=(file_path,))
            timer.daemon = True
            self._timers[file_path] = timer
            timer.start()

    def _flush_one(self, file_path: str) -> None:
        with self._lock:
            self._timers.pop(file_path, None)
            job = self._pending.pop(file_path, None)
        if job is None:
            return
        self._do_write(file_path, job["stars"])

    def _do_write(self, file_path: str, stars: int) -> None:
        try:
            res = self._writer.write_rating(file_path, stars)
            ok = bool(getattr(res, "success", False))
            err = None if ok else getattr(res, "error", "writeback failed")
        except Exception as e:  # writer blew up — record state, never crash the worker
            logger.error("rating writeback failed for %s", file_path, exc_info=True)
            ok, err = False, repr(e)
        with self._lock:
            self._counts[file_path] = self._counts.get(file_path, 0) + 1
            self._state[file_path] = {
                "status": "ok" if ok else "write_failed",
                "error": err,
                "stars": stars,
            }

    def flush(self) -> None:
        """Drain every pending debounced write synchronously (shutdown hook)."""
        with self._lock:
            timers = list(self._timers.items())
            jobs = dict(self._pending)
            self._timers.clear()
            self._pending.clear()
        for _fp, timer in timers:
            timer.cancel()
        for file_path, job in jobs.items():
            self._do_write(file_path, job["stars"])

    def write_count(self, file_path: str) -> int:
        with self._lock:
            return self._counts.get(file_path, 0)

    def status(self, file_path: str) -> dict:
        with self._lock:
            st = dict(self._state.get(file_path) or {})
            pending = file_path in self._pending
        if not st:
            return {"status": "pending" if pending else "ok",
                    "error": None, "stars": None, "pending": pending}
        st["pending"] = pending
        return st


_conn = local_db.connect(os.getenv("LOCAL_DB_PATH"))

# Shared rating writer + debounced file-writeback queue (C-WRITEBACK / B1).
# Rating file writes (POPM / \xa9rtg) are debounced + coalesced per track, off
# the UI thread. The queue is flushed synchronously at process exit (atexit) so
# no pending write is lost on early exit.
_rating_writer = wb.RatingWriter()
_writeback_queue = WritebackQueue(_rating_writer)
atexit.register(_writeback_queue.flush)


def _cloud_add(metadata: dict) -> dict:
    """Send metadata (only) to the cloud classify-proxy. Swappable for tests."""
    try:
        r = httpx.post(f"{CLOUD_URL}/api/add", json=metadata, headers=CLOUD_HEADERS, timeout=60)
        r.raise_for_status()
        return r.json()
    except Exception:
        logger.error("cloud /api/add failed for %s", metadata, exc_info=True)
        raise


class AddRequest(BaseModel):
    file_path: str
    writeback: bool = True  # write the [LV:] block to the local file
    settings: Optional[dict] = None  # writeback options (A6): writeContent/Location/…


class FilePathRequest(BaseModel):
    file_path: str


def _expand_file_path(file_path: str) -> str:
    return os.path.expanduser(file_path)


def _writeback(file_path: str, vibes: list, settings: Optional[dict] = None):
    """Write the [LV:] block to a local file, honoring the UI's writeback settings.
    Maps writeLocation → target field (comment vs grouping) and
    includeLvPrefix → the managed [LV:] wrapper. Genre target and the
    append/front/overwrite comment modes are deferred (MetadataWriteback's
    managed-block model covers comment/grouping)."""
    s = settings or {}
    loc = str(s.get("writeLocation") or "commentAppend")
    target = wb.WriteTarget.GROUPING if "grouping" in loc else wb.WriteTarget.COMMENT
    managed = bool((s.get("writeOptions") or {}).get("includeLvPrefix", True))
    tags = " | ".join(vibes)
    return wb.MetadataWriteback(target_field=target, managed=managed).write(file_path, tags)


def _source_key_from_payload(payload: dict) -> Optional[str]:
    """Stable browser/drop identity for classify-only /api/ingest rows.

    Native desktop drops use pywebviewFullPath → /api/add. The /api/ingest path is
    the browser/cloud fallback where distinct File objects may match the same
    commontrack_id, so include source filename/size (or caller-provided source_key)
    in the synthetic DB key to avoid silently collapsing unique files.
    """
    source_key = payload.get("source_key")
    if source_key:
        return str(source_key)
    filename = payload.get("source_filename") or payload.get("filename")
    size = payload.get("source_size") if payload.get("source_size") is not None else payload.get("size")
    if filename or size is not None:
        return json.dumps({"name": filename or "", "size": size}, sort_keys=True, separators=(",", ":"))
    return None


def _ingest_synthetic_key(payload: dict, meta: dict, derived: dict) -> str:
    cid = derived.get("commontrack_id")
    variant = derived.get("lyric_variant_kind") or "original"
    if cid is not None:
        base = f"drop:ct{cid}:{variant}"
    else:
        base = f"drop:{meta.get('artist','?')}|{meta.get('title','?')}"
    source_key = _source_key_from_payload(payload)
    if source_key:
        digest = hashlib.sha1(source_key.encode("utf-8", "ignore")).hexdigest()[:16]
        return f"{base}:src{digest}"
    return base


@app.post("/api/add")
def add(req: AddRequest):
    fp = _expand_file_path(req.file_path)
    p = Path(fp)
    if not p.is_file():
        raise HTTPException(404, f"file not found: {req.file_path}")
    suffix = p.suffix.lower()
    if suffix == ".m4p":
        raise HTTPException(415, "DRM-protected .m4p files are not supported")
    if suffix not in SUPPORTED_AUDIO_SUFFIXES:
        raise HTTPException(415, "unsupported audio format")

    # 1. Read identity tags LOCALLY via mutagen — the file never leaves.
    fr = _read_tags(fp)
    tags = fr.get("tags") or {}
    fname = fr.get("filename") or Path(fp).name
    parsed = _parse_filename(fname)
    artist = tags.get("artist") or parsed.get("parsed_artist")
    title = tags.get("title") or parsed.get("parsed_title")
    isrc = tags.get("isrc")
    content, _structural, markers = _detect_markers(f"{fname} {title or ''}")
    is_clean = content == "clean" or "clean" in [str(m).lower() for m in markers]
    variant_kind = "clean" if is_clean else None

    # 2. Cloud classify (metadata only: artist/title/isrc/variant_kind).
    derived = _cloud_add(
        {"artist": artist, "title": title, "isrc": isrc, "variant_kind": variant_kind}
    )
    derived["lyric_variant_kind"] = derived.get("lyric_variant_kind") or variant_kind

    # Stream C: remember the Musixmatch cover URL (if any) keyed by commontrack_id,
    # so /api/cover can lazily fetch + cache the art for the ~30 art-less tracks
    # (embedded art is always served first — this only fills what would 404).
    # This runs on EVERY add regardless of which cloud cache path served the match;
    # the bytes are fetched later, only when a cover is actually requested.
    _cid_for_cover = derived.get("commontrack_id")
    _cover_url = (derived.get("match") or {}).get("cover_url")
    if _cid_for_cover is not None and _cover_url:
        local_db.set_cover_url(_conn, _cid_for_cover, _cover_url)

    # Display truth = the FILE's own ID3 tags (variant intact). The cloud's matched
    # title/artist (canonical, variant-normalized) are kept only in match.matched_*.
    # We normalize for MATCHING only — never strip the DJ-pool variant for display,
    # so an Intro version and the normal version remain distinguishable.
    derived["title"] = title
    derived["artist"] = artist

    # 2b. DJ metadata read LOCALLY from the file (never uploaded). The cloud
    #     classify result is derived-only (spec §10) and lacks BPM/Key/Energy/
    #     Time/genre, so we graft the file's own tags onto the derived dict
    #     before storing in the Local DB. Duration is reliable from mutagen;
    #     BPM/Key/Energy are best-effort (Mixed In Key freeform atoms are often
    #     not surfaced by easy-mode mutagen and stay None → UI renders "—").
    audio = fr.get("audio") or {}
    derived["duration"] = audio.get("duration_s")
    derived["album"] = tags.get("album")
    derived["genre"] = tags.get("genre")
    date = tags.get("date")
    derived["year"] = (str(date)[:4] if date else None)
    derived["bpm"] = tags.get("bpm")
    derived["key"] = tags.get("key")
    derived["energy"] = tags.get("energy")
    derived["grouping"] = tags.get("grouping")
    derived["label"] = tags.get("label")
    derived["rating"] = tags.get("rating")  # 0-5 stars from the file's POPM/iTunes tag
    derived["composer"] = tags.get("composer")
    derived["comment"] = tags.get("comment")
    derived["remix"] = tags.get("remix")
    derived["volume"] = tags.get("volume")
    derived["bitrate"] = audio.get("bitrate")
    derived["sample_rate"] = audio.get("sample_rate")
    derived["sampleRate"] = derived["sample_rate"]
    derived["file_size"] = fr.get("size_bytes")
    derived["fileSize"] = derived["file_size"]
    container = str(audio.get("container") or "").lower()
    file_type_map = {"mp3": "MP3", "m4a": "AAC", "aac": "AAC", "mp4": "AAC",
                     "aiff": "AIFF", "aif": "AIFF", "flac": "FLAC", "wav": "WAV", "ogg": "OGG"}
    derived["file_type"] = file_type_map.get(container, container.upper() if container else None)
    derived["fileType"] = derived["file_type"]

    # 3. Write [LV:] to the LOCAL file via mutagen (insert/update + backup),
    #    honoring the writeback settings the UI sent (writeLocation → field,
    #    includeLvPrefix → managed [LV:] wrapper).
    lv_written = False
    writeback_error: Optional[str] = None
    if req.writeback and derived.get("vibes"):
        try:
            res = _writeback(fp, derived["vibes"], req.settings)
            lv_written = bool(getattr(res, "success", False))
            if not lv_written:
                writeback_error = getattr(res, "error", "writeback failed")
        except Exception as e:  # writeback failure is data, not a crash
            logger.warning("[LV:] writeback failed for %s", fp, exc_info=True)
            writeback_error = repr(e)

    # 4. Store in the Local DB.
    local_db.upsert(_conn, fp, derived, lv_written=lv_written)

    return {
        "file_path": fp,
        "lv_written": lv_written,
        "writeback_error": writeback_error,
        "identity": {"artist": artist, "title": title, "isrc": isrc, "variant_kind": variant_kind},
        **derived,
    }


@app.get("/api/library")
def library():
    return {"tracks": local_db.list_tracks(_conn)}


class ColumnLayoutRequest(BaseModel):
    # E1 (Pass 6 §3.x Column settings per view type): per-profile column
    # visibility + ordering. ``profile`` is a coarse layout profile
    # (library_all / analysis_queue / vibe_views / chart_views) — NOT per tab or
    # per instance. ``visible``/``order`` are column-id arrays; ``widths`` maps
    # column id -> px width for resizable headers.
    profile: str
    visible: list
    order: list
    widths: dict = {}


@app.get("/api/columns")
def get_columns(profile: str):
    """E1: return a profile's saved column layout as ``{visible, order, widths}``,
    or ``null`` when unset so the UI falls back to its per-profile defaults.
    Local app only — column layouts are a per-user library preference."""
    layout = local_db.get_column_layout(_conn, profile)
    if not layout:
        return None
    return {"visible": layout.get("visible") or [], "order": layout.get("column_order") or [], "widths": layout.get("widths") or {}}


@app.post("/api/columns")
def set_columns(req: ColumnLayoutRequest):
    """E1/T6: upsert a profile's column layout (visible + order + widths).
    Persisted in ``library_column_layouts`` via ``local_db.set_column_layout``."""
    if not req.profile:
        raise HTTPException(400, "profile required")
    local_db.set_column_layout(_conn, req.profile, req.visible, req.order, req.widths)
    return {"ok": True, "profile": req.profile}


class ChartConfigSectionRequest(BaseModel):
    id: str
    charts: list


class ChartConfigRequest(BaseModel):
    sections: list[ChartConfigSectionRequest]


class SidebarOrderRequest(BaseModel):
    kind: str
    order: list


def _chart_fixture_config() -> dict:
    """Return chart config defaults/options from the local chart fixture shape.
    User config stores chart IDs only; available options remain fixture-derived."""
    import charts_loader
    payload = charts_loader.load()
    sections = []
    available: dict[str, list[dict[str, Any]]] = {}
    for cat in payload.get("categories") or []:
        sid = cat.get("id")
        if not sid:
            continue
        opts = []
        for ch in cat.get("charts") or []:
            cid = ch.get("id")
            if not cid:
                continue
            opts.append({
                "id": cid,
                "name": ch.get("name") or cid,
                "trackCount": len(ch.get("trackIds") or []),
            })
        available[sid] = opts
        sections.append({
            "id": sid,
            "name": cat.get("name") or sid,
            "charts": [o["id"] for o in opts],
        })
    return {"sections": sections, "available": available}


def _merged_chart_config() -> dict:
    defaults = _chart_fixture_config()
    saved = local_db.get_ui_config(_conn, "chart_config") or {}
    saved_by_id = {s.get("id"): s for s in (saved.get("sections") or []) if isinstance(s, dict)}
    out_sections = []
    for sec in defaults["sections"]:
        sid = sec["id"]
        valid = {o["id"] for o in defaults["available"].get(sid, [])}
        saved_charts = saved_by_id.get(sid, {}).get("charts")
        charts = [c for c in (saved_charts if isinstance(saved_charts, list) else sec["charts"]) if c in valid]
        out_sections.append({"id": sid, "name": sec["name"], "charts": charts})
    return {"sections": out_sections, "available": defaults["available"]}


@app.get("/api/chart-config")
def get_chart_config():
    """Issues 7 S3/S4: local-only chart enable/order config. Defaults and
    available chart options are derived from /api/charts fixtures; persisted
    config stores enabled chart IDs/order per source section."""
    return _merged_chart_config()


@app.post("/api/chart-config")
def set_chart_config(req: ChartConfigRequest):
    local_db.set_ui_config(_conn, "chart_config", {
        "sections": [{"id": s.id, "charts": list(s.charts or [])} for s in req.sections]
    })
    return {"ok": True}


def _valid_sidebar_kind(kind: str) -> bool:
    return kind in {"vibes", "charts", "playlists"}


@app.get("/api/sidebar-order")
def get_sidebar_order(kind: str):
    if not _valid_sidebar_kind(kind):
        raise HTTPException(400, "kind must be vibes, charts, or playlists")
    payload = local_db.get_ui_config(_conn, f"sidebar_order:{kind}") or {}
    order = payload.get("order") if isinstance(payload, dict) else []
    return {"kind": kind, "order": order if isinstance(order, list) else []}


@app.post("/api/sidebar-order")
def set_sidebar_order(req: SidebarOrderRequest):
    if not _valid_sidebar_kind(req.kind):
        raise HTTPException(400, "kind must be vibes, charts, or playlists")
    local_db.set_ui_config(_conn, f"sidebar_order:{req.kind}", {"order": list(req.order or [])})
    return {"ok": True, "kind": req.kind}


class VibeRequest(BaseModel):
    # UI-shape custom vibe. ``id`` is the DB int id — None on create (POST),
    # required on upsert (PUT). UI ``tags``/``excludeTags`` map to DB
    # ``additive_tags``/``exclude_tags``.
    id: Optional[int] = None
    name: str
    icon: Optional[str] = None
    tags: Optional[list] = None
    excludeTags: Optional[list] = None
    description: Optional[str] = None
    enabled: Optional[bool] = None


def _vibe_db_to_ui(row: dict) -> dict:
    """Map a ``list_custom_vibes`` row (additive_tags/exclude_tags already
    JSON-decoded, ``enabled`` already bool) to the UI shape (tags/excludeTags)."""
    return {
        "id": row["id"],
        "name": row["name"],
        "icon": row["icon"],
        "tags": row.get("additive_tags") or [],
        "excludeTags": row.get("exclude_tags") or [],
        "description": row["description"],
        "enabled": bool(row["enabled"]) if row["enabled"] is not None else True,
    }


def _vibe_ui_to_db(vibe: VibeRequest) -> dict:
    """Map a UI-shape vibe to the ``upsert_custom_vibe`` dict shape."""
    return {
        "id": vibe.id,
        "name": vibe.name,
        "icon": vibe.icon,
        "additive_tags": vibe.tags or [],
        "exclude_tags": vibe.excludeTags or [],
        "description": vibe.description,
        "enabled": True if vibe.enabled is None else bool(vibe.enabled),
    }


def _get_vibe_row(vid: int) -> Optional[dict]:
    return next((r for r in local_db.list_custom_vibes(_conn) if r["id"] == vid), None)


@app.get("/api/vibes")
def list_vibes():
    """Custom vibes (user-defined filter presets), DB-backed (Pass 6 A2).

    The local DB is the source of truth; the UI's localStorage is a read-through
    cache. Returns UI-shape rows (``tags``/``excludeTags``, bool ``enabled``)."""
    return {"vibes": [_vibe_db_to_ui(r) for r in local_db.list_custom_vibes(_conn)]}


@app.post("/api/vibes")
def create_vibe(req: VibeRequest):
    """Create a custom vibe (UI shape, no id). Returns the vibe with its DB id."""
    db = _vibe_ui_to_db(req)
    db["id"] = None  # POST always creates (never updates by id)
    vid = local_db.upsert_custom_vibe(_conn, db)
    row = _get_vibe_row(vid)
    return {"vibe": _vibe_db_to_ui(row) if row else {"id": vid}}


@app.put("/api/vibes")
def upsert_vibe(req: VibeRequest):
    """Update a custom vibe by id (full UI shape, WITH id). Returns the vibe."""
    if req.id is None:
        raise HTTPException(400, "id required for PUT /api/vibes")
    if _get_vibe_row(req.id) is None:
        raise HTTPException(404, "vibe not found")
    vid = local_db.upsert_custom_vibe(_conn, _vibe_ui_to_db(req))
    row = _get_vibe_row(vid)
    return {"vibe": _vibe_db_to_ui(row) if row else {"id": vid}}


@app.delete("/api/vibes")
def delete_vibe(id: int):
    """Delete a custom vibe by id. Returns ``{ok}``; ``ok=False`` if no such row."""
    return {"ok": local_db.delete_custom_vibe(_conn, id)}


# ── Playlists (local-plane only; never touches the cloud proxy) ───────────────
# Membership + ordering persist in the local DB; library rows are never modified.
class PlaylistRequest(BaseModel):
    name: Optional[str] = None
    icon: Optional[str] = None


class AddMemberRequest(BaseModel):
    file_path: str


class ReorderRequest(BaseModel):
    # Desired member order as a list of file_paths (the membership key for owned
    # real paths AND file-less drop:/chart: rows). Each becomes position = its
    # index; duplicates are supported (a track may appear more than once).
    order: Optional[list] = None


class ExportFilesRequest(BaseModel):
    # T7 Export files: destination directory for copying each OWNED member's real
    # file UNCHANGED (shutil.copy2; same filename, unrenamed). Local-plane only.
    dest_dir: str


# ── T7 Playlist export helpers (local-plane; nothing is uploaded) ─────────────
# Ownership matches the UI hasRealAudioFile predicate VERBATIM: a real, non-
# synthetic file_path (NOT drop:/chart:). Owned members have a real absolute
# file_path; unowned members are file-less drop:/chart: synthetic rows (created
# via /api/ingest) that resolve to a library row but have NO file on disk.
def _is_owned_path(file_path: str) -> bool:
    s = str(file_path or "")
    return bool(s) and not s.startswith("drop:") and not s.startswith("chart:")


def _playlist_or_404(pid: int) -> None:
    if not any(p["id"] == pid for p in local_db.list_playlists(_conn)):
        raise HTTPException(404, "playlist not found")


def _export_members(pid: int) -> dict:
    """Classify a playlist's members for export. Returns:
      entries     — OWNED members as {artist,title,path} (path = absolute
                    file_path; the library row's file_path IS already absolute
                    for owned rows, expanduser applied defensively). Owned-only
                    → .m3u8 export (the UI renders the text from `entries`).
      unowned_rows— UNOWNED members as {artist,title,isrc,vibes} → to-source CSV
                    (the DJ's acquisition shopping list; excluded from .m3u8).
      owned/unowned/total — counts for the pre-export summary.
    artist/title/isrc/vibes resolve from the library row for each member's
    file_path (fall back to ""/[] when unknown; owned rows always have a row)."""
    members = local_db.list_members(_conn, pid)
    entries, unowned_rows = [], []
    for m in members:
        fp = m.get("file_path") or ""
        row = local_db.get(_conn, fp) or {}
        if _is_owned_path(fp):
            entries.append({
                "artist": row.get("artist") or "",
                "title": row.get("title") or "",
                "path": _expand_file_path(fp),
            })
        else:
            unowned_rows.append({
                "artist": row.get("artist") or "",
                "title": row.get("title") or "",
                "isrc": row.get("isrc") or "",
                "vibes": row.get("vibes") or [],
            })
    return {"entries": entries, "unowned_rows": unowned_rows,
            "owned": len(entries), "unowned": len(unowned_rows), "total": len(members)}


def _build_tosource_csv(unowned_rows: list) -> str:
    """CSV (artist,title,isrc,vibes) of UNOWNED members — the to-source shopping
    list. vibes (a list) is joined with '; '. UTF-8 text (no BOM). Owned members
    are already on disk, so they are excluded."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["artist", "title", "isrc", "vibes"])
    for r in unowned_rows:
        w.writerow([r.get("artist") or "", r.get("title") or "",
                    r.get("isrc") or "", "; ".join(r.get("vibes") or [])])
    return buf.getvalue()


@app.get("/api/playlists")
def list_playlists():
    """All playlists ordered by (position, id): id/name/icon/created_at/position."""
    return {"playlists": local_db.list_playlists(_conn)}


@app.post("/api/playlists")
def create_playlist(req: PlaylistRequest):
    """Create a playlist (body {name, icon?}). Returns {id}."""
    if not req.name:
        raise HTTPException(400, "name required")
    return {"id": local_db.create_playlist(_conn, req.name, req.icon)}


@app.put("/api/playlists/{pid}")
def update_playlist(pid: int, req: PlaylistRequest):
    """Rename a playlist (and optionally set icon). Body {name, icon?}.
    icon is only updated when supplied (not None). 404 if the id is unknown."""
    if not req.name:
        raise HTTPException(400, "name required")
    if not local_db.rename_playlist(_conn, pid, req.name, req.icon):
        raise HTTPException(404, "playlist not found")
    return {"ok": True}


@app.delete("/api/playlists/{pid}")
def delete_playlist(pid: int):
    """Delete a playlist and cascade its members. Library rows are untouched.
    404 if the id is unknown."""
    if not local_db.delete_playlist(_conn, pid):
        raise HTTPException(404, "playlist not found")
    return {"ok": True}


@app.get("/api/playlists/{pid}/tracks")
def list_playlist_tracks(pid: int):
    """List a playlist's members in position order (file_path/position/added_at)."""
    return {"tracks": local_db.list_members(_conn, pid)}


@app.post("/api/playlists/{pid}/members")
def add_playlist_member(pid: int, req: AddMemberRequest):
    """Append a member (body {file_path}) to a playlist. file_path is the
    membership key for owned real paths AND file-less drop:/chart: rows.
    Duplicates are allowed (the member PK includes position). 404 if the
    playlist id is unknown (mirrors PUT/DELETE). Local-plane only."""
    if not any(p["id"] == pid for p in local_db.list_playlists(_conn)):
        raise HTTPException(404, "playlist not found")
    local_db.add_member(_conn, pid, req.file_path)
    return {"ok": True}


@app.put("/api/playlists/{pid}/order")
def reorder_playlist_members(pid: int, req: ReorderRequest):
    """Rewrite member positions to match the given file_path order (chart-position
    pattern: stored position is shown as the # column; manual drag-reorder rewrites
    positions; sorting by other columns is a non-destructive view). `order` is the
    desired sequence of file_paths; each becomes position = its index. Duplicate
    file_paths are supported (each occurrence consumes the next member slot);
    members present but missing from `order` are preserved and appended in their
    prior relative order (handled by reorder_members). 404 if the playlist id is
    unknown (mirrors PUT/DELETE). Local-plane only."""
    if not req.order or not isinstance(req.order, list) \
            or not all(isinstance(x, str) for x in req.order):
        raise HTTPException(400, "order must be a list of strings")
    if not any(p["id"] == pid for p in local_db.list_playlists(_conn)):
        raise HTTPException(404, "playlist not found")
    local_db.reorder_members(_conn, pid, list(req.order))
    return {"ok": True}


@app.get("/api/playlists/{pid}/export")
def export_playlist(pid: int, fmt: str = Query("m3u8", alias="format")):
    """Export a playlist (local-plane only; nothing is uploaded).

    ?format=m3u8 (default) → {entries, owned, unowned, total} where `entries` is
      the OWNED members as {artist,title,path} (path = the absolute file_path).
      drop:/chart: unowned members are EXCLUDED — they have no file, so they
      never become broken/placeholder paths. The UI renders the .m3u8 TEXT from
      `entries` via a pure client-side fn (buildM3u8, node-tested) and downloads
      it as <name>.m3u8 (UTF-8, no BOM; the Blob path never prepends a BOM).
    ?format=tosource → {content, owned, unowned, total} where `content` is a CSV
      (artist,title,isrc,vibes) of the UNOWNED members — the DJ's acquisition
      shopping list (owned tracks are already on disk, so excluded).

    404 if the playlist id is unknown (mirrors PUT/DELETE/members). 400 for an
    unknown format.
    """
    _playlist_or_404(pid)
    data = _export_members(pid)
    if fmt == "m3u8":
        return {"entries": data["entries"], "owned": data["owned"],
                "unowned": data["unowned"], "total": data["total"]}
    if fmt == "tosource":
        return {"content": _build_tosource_csv(data["unowned_rows"]),
                "owned": data["owned"], "unowned": data["unowned"], "total": data["total"]}
    raise HTTPException(400, "format must be m3u8 or tosource")


@app.post("/api/playlists/{pid}/export-files")
def export_files(pid: int, req: ExportFilesRequest):
    """Copy each OWNED member's real audio file into dest_dir UNCHANGED (same
    filename, unrenamed; shutil.copy2 preserves metadata). Unowned members and
    any missing files are SKIPPED — one missing file never errors the whole
    batch. Returns {copied, skipped}. The originals are never modified.
    Local-plane only. 404 if the playlist id is unknown, 400 if dest_dir empty.
    """
    _playlist_or_404(pid)
    dest = (req.dest_dir or "").strip()
    if not dest:
        raise HTTPException(400, "dest_dir required")
    dest_path = Path(_expand_file_path(dest))
    dest_path.mkdir(parents=True, exist_ok=True)
    copied = skipped = 0
    for m in local_db.list_members(_conn, pid):
        fp = m.get("file_path") or ""
        if not _is_owned_path(fp):          # unowned → no file to copy
            skipped += 1
            continue
        src = Path(_expand_file_path(fp))
        if not src.is_file():               # owned but missing on disk → skip
            skipped += 1
            continue
        try:
            shutil.copy2(src, dest_path / src.name)
            copied += 1
        except OSError as e:                # never error the whole batch
            logger.warning("export-files skip %s: %r", fp, e)
            skipped += 1
    return {"copied": copied, "skipped": skipped}


@app.post("/api/playlists/{pid}/remove-duplicates")
def remove_playlist_duplicates(pid: int):
    """Delete duplicate members within a playlist, keeping the FIRST occurrence of
    each file_path (the one at MIN(position)) — mirrors Traktor. Returns
    {removed: <count>}; a dup-free playlist returns removed=0 and changes
    nothing. 404 if the playlist id is unknown (mirrors PUT/DELETE/export).
    Local-plane only."""
    _playlist_or_404(pid)
    removed = local_db.remove_duplicates(_conn, pid)
    return {"removed": removed}


@app.get("/api/audio")
def audio(file_path: str):
    p = Path(_expand_file_path(file_path))
    if not p.is_file() or p.suffix.lower() not in SUPPORTED_AUDIO_SUFFIXES:
        raise HTTPException(404, "file not found")
    media_types = {
        ".mp3": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".mp4": "audio/mp4",
        ".aac": "audio/aac",
        ".flac": "audio/flac",
        ".wav": "audio/wav",
        ".ogg": "audio/ogg",
        ".aiff": "audio/aiff",
        ".aif": "audio/aiff",
    }
    return FileResponse(str(p), media_type=media_types.get(p.suffix.lower(), "application/octet-stream"))


@app.get("/api/discover/preview")
def discover_preview(isrc: str = "", artist: str = "", title: str = ""):
    """30s iTunes preview for chart/catalog tracks without a local audio file.
    Keyless iTunes API (no key needed). The frontend never contacts Apple —
    this endpoint resolves and streams the preview audio. Tries ISRC lookup
    first, then falls back to artist+title search."""
    import urllib.parse
    results = []
    # 1. Try ISRC lookup (most precise)
    if isrc:
        try:
            r = httpx.get(
                f"https://itunes.apple.com/lookup?isrc={isrc}&country=US",
                timeout=5.0,
            )
            results = r.json().get("results", [])
        except httpx.HTTPError:
            pass
    # 2. Fallback: search by artist+title
    if not results and artist and title:
        try:
            term = urllib.parse.quote(f"{title} {artist}")
            r = httpx.get(
                f"https://itunes.apple.com/search?term={term}&media=music&limit=1&country=US",
                timeout=5.0,
            )
            results = r.json().get("results", [])
        except httpx.HTTPError:
            pass
    if not results:
        raise HTTPException(404, "no preview available")
    preview_url = results[0].get("previewUrl")
    if not preview_url:
        raise HTTPException(404, "track found but no preview available")
    try:
        audio_resp = httpx.get(preview_url, timeout=10.0, follow_redirects=True)
        return Response(
            content=audio_resp.content,
            media_type="audio/mp4",
            headers={"Cache-Control": "public, max-age=3600"},
        )
    except httpx.HTTPError:
        raise HTTPException(502, "preview stream failed")


def _embedded_art(p: Path):
    """Extract the first embedded artwork from a LOCAL audio file. Returns
    (data, mime); (None, None) when no embedded art is present, including when
    mutagen can't parse the file at all. Extraction order (unchanged): direct
    `.pictures` → ID3 APIC frames → MP4 `covr` atoms."""
    try:
        mf = MutagenFile(str(p))
    except Exception:
        mf = None
    if not mf:
        return None, None

    pictures = getattr(mf, "pictures", None)
    if pictures:
        pic = pictures[0]
        d = getattr(pic, "data", None)
        if d:
            return d, getattr(pic, "mime", None)

    tags = getattr(mf, "tags", None)
    if tags:
        frames = []
        getall = getattr(tags, "getall", None)
        if callable(getall):
            frames = list(getall("APIC"))
        if not frames:
            try:
                frames = [v for v in tags.values() if getattr(v, "FrameID", None) == "APIC"]
            except AttributeError:
                frames = []
        if frames:
            frame = frames[0]
            d = getattr(frame, "data", None)
            if d:
                return d, getattr(frame, "mime", None)
        covr = tags.get("covr") if hasattr(tags, "get") else None
        if covr:
            cover_obj = covr[0]
            d = bytes(cover_obj)
            if d:
                fmt = getattr(cover_obj, "imageformat", None)
                return d, "image/png" if fmt == 14 else "image/jpeg"
    return None, None


def _fetch_cover_image(url: str):
    """Fetch Musixmatch cover-art bytes from a CDN URL. Returns (bytes, mime) or
    None on failure. Swappable (tests monkeypatch this) — the real default hits
    the Musixmatch image CDN once per art-less track, then the bytes are cached."""
    try:
        r = httpx.get(url, timeout=20)
        r.raise_for_status()
        mime = r.headers.get("content-type") or "image/jpeg"
        return r.content, mime
    except Exception:
        logger.warning("MM cover fetch failed: %s", url, exc_info=True)
        return None


def _serve_cached_cover(file_path: str):
    """Stream C fallback for tracks with no embedded art. Resolves the track's
    commontrack_id, then serves cached MM bytes (fetching + caching on the first
    miss if only the URL is remembered). Returns a Response or None (caller 404s)."""
    row = local_db.get(_conn, _expand_file_path(file_path))
    if not row:
        return None
    cid = row.get("commontrack_id")
    if cid is None:
        return None
    cached = local_db.get_cover(_conn, cid)
    if not cached:
        return None
    blob = cached.get("art_bytes")
    if blob:
        return Response(content=blob, media_type=cached.get("mime") or "image/jpeg")
    url = cached.get("cover_url")
    if not url:
        return None
    fetched = _fetch_cover_image(url)
    if not fetched:
        return None
    data, mime = fetched
    local_db.set_cover_bytes(_conn, cid, data, mime or "image/jpeg")
    return Response(content=data, media_type=mime or "image/jpeg")


@app.get("/api/cover")
def cover(file_path: str):
    """Serve embedded artwork from a LOCAL audio file; when the file has none,
    fall back to the cached Musixmatch album cover (Stream C). Fallback chain:
    **embedded → cached MM → 404**. The file/bytes stay on this machine; only the
    local webview requests the image, and the MM cover is cached locally only."""
    p = Path(_expand_file_path(file_path))
    if not p.is_file() or p.suffix.lower() not in SUPPORTED_AUDIO_SUFFIXES:
        raise HTTPException(404, "file not found")
    data, mime = _embedded_art(p)
    if data:
        return Response(content=data, media_type=mime or "image/jpeg")
    cover_resp = _serve_cached_cover(file_path)
    if cover_resp is not None:
        return cover_resp
    raise HTTPException(404, "no embedded art")


@app.get("/api/charts")
def charts():
    """Serve chart fixtures directly from the local machine (it has
    test_data/charts/), so the Discover tab works without the cloud. Fall back
    to the cloud proxy only if local fixtures are absent."""
    import charts_loader
    payload = charts_loader.load()
    if payload.get("categories"):
        return payload
    try:
        r = httpx.get(f"{CLOUD_URL}/api/charts", headers=CLOUD_HEADERS, timeout=20)
        r.raise_for_status()
        return r.json()
    except httpx.HTTPError:
        return payload  # empty — Discover tab shows the offline notice


@app.get("/api/detail")
def detail(artist: Optional[str] = None, title: Optional[str] = None):
    """Proxy the cloud live-analysis subset for the detail pane (spec §10:
    session-only, never persisted). 404 stays 404; cloud errors → 503."""
    try:
        r = httpx.get(f"{CLOUD_URL}/api/detail",
                      params={"artist": artist, "title": title},
                      headers=CLOUD_HEADERS, timeout=30)
        if r.status_code == 404:
            raise HTTPException(404, "no_match")
        r.raise_for_status()
        return r.json()
    except httpx.HTTPError as e:
        if isinstance(e, HTTPException):
            raise
        raise HTTPException(503, "cloud detail unavailable")


@app.get("/api/lyrics")
def lyrics(artist: Optional[str] = None, title: Optional[str] = None):
    """Proxy cloud live lyrics review text. 404 stays 404; cloud errors → 503."""
    try:
        r = httpx.get(f"{CLOUD_URL}/api/lyrics",
                      params={"artist": artist, "title": title},
                      headers=CLOUD_HEADERS, timeout=30)
        if r.status_code == 404:
            raise HTTPException(404, "no_match")
        r.raise_for_status()
        return r.json()
    except httpx.HTTPError as e:
        if isinstance(e, HTTPException):
            raise
        raise HTTPException(503, "cloud lyrics unavailable")


@app.get("/api/lyrics/translation")
def lyrics_translation(artist: Optional[str] = None, title: Optional[str] = None,
                       lang: str = "en"):
    """Proxy cloud line-aligned translation. 404 stays 404; cloud errors → 503."""
    try:
        r = httpx.get(f"{CLOUD_URL}/api/lyrics/translation",
                      params={"artist": artist, "title": title, "lang": lang},
                      headers=CLOUD_HEADERS, timeout=30)
        if r.status_code == 404:
            raise HTTPException(404, "no_match")
        r.raise_for_status()
        return r.json()
    except httpx.HTTPError as e:
        if isinstance(e, HTTPException):
            raise
        raise HTTPException(503, "cloud translation unavailable")


@app.post("/api/classify")
def classify_meta(payload: dict):
    """Metadata-only classify proxy → cloud ``/api/add``. Used for chart-seed
    tap-to-classify and any no-file path. The local ``/api/add`` is file-based
    (mutagen writeback); this is the metadata-only route that also works on the
    cloud app, so the UI can POST ``/api/classify`` uniformly on either backend.
    """
    try:
        r = httpx.post(f"{CLOUD_URL}/api/add", json=payload, headers=CLOUD_HEADERS, timeout=60)
        r.raise_for_status()
        return r.json()
    except httpx.HTTPError as e:
        logger.warning("cloud classify unavailable", exc_info=True)
        if isinstance(e, HTTPException):
            raise
        raise HTTPException(503, "cloud classify unavailable")


@app.post("/api/ingest")
def ingest(payload: dict):
    """Drag-and-drop intake for the LOCAL app. The pywebview webview does NOT
    expose real file paths on the HTML5 drop event, so a dropped file can be
    read client-side (jsmediatags) but cannot be opened for [LV:] writeback.
    This classifies the metadata and persists it as a classify-only library
    entry keyed by a synthetic path, so the track appears with real vibes.
    Use the + Add Tracks native dialog for full add + [LV:] writeback."""
    meta = {k: payload.get(k) for k in
            ("artist", "title", "isrc", "commontrack_id", "variant_kind")
            if payload.get(k) is not None}
    extra = {}
    for key in ("album", "year", "genre", "bpm", "key", "energy"):
        value = payload.get(key)
        if value is not None and str(value).strip() != "":
            extra[key] = str(value)
    if "duration" in payload:
        try:
            extra["duration"] = float(payload.get("duration")) if payload.get("duration") not in (None, "") else None
        except (TypeError, ValueError):
            extra["duration"] = None
    if not (meta.get("artist") and meta.get("title")) and meta.get("commontrack_id") is None:
        raise HTTPException(400, "Provide artist+title, or commontrack_id")
    try:
        derived = _cloud_add(meta)
    except Exception as e:
        logger.error("ingest classify failed for %s", meta, exc_info=True)
        raise HTTPException(502, f"classify failed: {e!r}")
    derived["lyric_variant_kind"] = derived.get("lyric_variant_kind") or meta.get("variant_kind")
    if derived.get("matched") is False:
        derived = {
            **derived,
            "artist": derived.get("artist") or meta.get("artist"),
            "title": derived.get("title") or meta.get("title"),
            "isrc": derived.get("isrc") or meta.get("isrc"),
            "commontrack_id": derived.get("commontrack_id") or meta.get("commontrack_id"),
            "lyric_variant_kind": derived.get("lyric_variant_kind") or meta.get("variant_kind"),
            "explicit_level": derived.get("explicit_level"),
            "vibes": [],
            "atomic_tags": [],
            "reasons": derived.get("reasons") or ["No Match Found"],
            "match": derived.get("match") or {},
        }

    # Display truth = the dropped file/payload identity. Matching may normalize a
    # DJ-pool title for lookup, but the UI row must keep the file's own title and
    # artist; canonical cloud identity belongs only in match.matched_*.
    if meta.get("artist"):
        derived["artist"] = meta.get("artist")
    if meta.get("title"):
        derived["title"] = meta.get("title")
    if meta.get("isrc"):
        derived["isrc"] = meta.get("isrc")

    derived = {**derived, **extra}
    synth = _ingest_synthetic_key(payload, meta, derived)
    local_db.upsert(_conn, synth, derived, lv_written=False)
    return {"file_path": synth, "synthetic": True, "lv_written": False, **derived}


@app.delete("/api/remove")
def remove(req: FilePathRequest):
    """Remove a track from the local library. Deletes the metadata row only —
    the audio file on disk is never touched."""
    if not Path(req.file_path):
        raise HTTPException(400, "file_path required")
    removed = local_db.delete(_conn, req.file_path)
    return {"removed": removed, "file_path": req.file_path}


@app.post("/api/retag")
def retag(req: AddRequest):
    """Re-write the [LV:] block to the local file from the stored vibes (e.g.
    after the user changes writeback settings). Re-uses the add() writeback path
    but does NOT re-classify."""
    row = local_db.get(_conn, req.file_path)
    if not row:
        raise HTTPException(404, "track not in library")
    vibes = row.get("vibes") or []
    if not vibes:
        raise HTTPException(409, "no vibes to write")
    lv_written = False
    writeback_error: Optional[str] = None
    try:
        res = _writeback(req.file_path, vibes, req.settings)
        lv_written = bool(getattr(res, "success", False))
        if not lv_written:
            writeback_error = getattr(res, "error", "writeback failed")
    except Exception as e:
        logger.warning("retag writeback failed for %s", req.file_path, exc_info=True)
        writeback_error = repr(e)
    local_db.upsert(_conn, req.file_path, {**row, "match": row.get("match") or {}},
                    lv_written=lv_written)
    return {"file_path": req.file_path, "lv_written": lv_written,
            "writeback_error": writeback_error}


def update_track_metadata(track_id: str, fields: dict) -> dict:
    """Shared metadata-edit entry point (C-WRITEBACK, spec §4.x).

    Writes the local DB synchronously (the source of truth for the UI), then
    schedules file writes per a per-field policy:
      * ``rating``        → debounced, batched file write (POPM / ``\\xa9rtg``);
        multiple edits to the same track within ~1.5 s coalesce into one write.
      * ``vibes`` (manual override), ``moods``, ``themes`` → **DB-only** (NO file
        write). The ``[LV:]`` block is written only by the explicit
        ``_writeback`` / ``/api/retag`` path — it is never auto-rewritten here.

    Returns a status dict including the per-track writeback state (pending /
    write_failed) so the UI can surface pending/failed edits and retry.
    """
    file_path = track_id
    db_fields = {k: v for k, v in (fields or {}).items()
                 if k in ("rating", "vibes", "moods", "themes")}
    if db_fields:
        local_db.update_fields(_conn, file_path, db_fields)

    pending: list = []
    for field, value in (fields or {}).items():
        if field == "rating":
            try:
                _writeback_queue.schedule_rating(file_path, int(value))
            except (TypeError, ValueError):
                continue
            pending.append("rating")

    row = local_db.get(_conn, file_path) or {}
    return {
        "ok": True,
        "file_path": file_path,
        "pending": pending,
        "rating": row.get("rating"),
        "writeback_status": _writeback_queue.status(file_path),
    }


class MetadataUpdateRequest(BaseModel):
    file_path: Optional[str] = None
    track_id: Optional[str] = None
    fields: dict


@app.post("/api/metadata")
def update_metadata(req: MetadataUpdateRequest):
    """C-WRITEBACK shared writeback endpoint (local-app only). Accepts
    ``{file_path | track_id, fields}`` and routes through
    ``update_track_metadata``: DB writes synchronously, ``rating`` schedules a
    debounced file write, and ``moods``/``themes``/``vibes`` are DB-only. The
    ``[LV:]`` block is untouched here (explicit add/re-tag only)."""
    track_id = req.track_id or req.file_path
    if not track_id:
        raise HTTPException(400, "track_id or file_path required")
    if not local_db.get(_conn, track_id):
        raise HTTPException(404, "track not in library")
    return update_track_metadata(track_id, req.fields)


@app.post("/api/reveal")
def reveal(req: FilePathRequest):
    """Reveal a track's file in the OS file manager (macOS Finder, Explorer,
    etc.). The file_path must exist on this machine (library-only)."""
    import subprocess
    import sys as _sys
    p = Path(req.file_path)
    if not p.exists():
        raise HTTPException(404, "file not found")
    try:
        if _sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(p)])
        elif _sys.platform.startswith("win"):
            subprocess.Popen(["explorer", "/select,", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p.parent)])
    except Exception as e:  # reveal failure is non-fatal
        raise HTTPException(500, f"reveal failed: {e!r}")
    return {"revealed": str(p)}


@app.post("/api/reveal-log-folder")
def reveal_log_folder():
    """LOCAL-APP ONLY: reveal the rolling log folder without exposing its raw
    filesystem path to the browser UI. The Troubleshoot modal displays a stable
    sanitized path while this endpoint uses LOG_PATH server-side."""
    import subprocess
    import sys as _sys
    folder = LOG_PATH.parent
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if _sys.platform == "darwin":
            subprocess.Popen(["open", str(folder)])
        elif _sys.platform.startswith("win"):
            subprocess.Popen(["explorer", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])
    except Exception as e:
        raise HTTPException(500, f"reveal log folder failed: {e!r}")
    return {"revealed": "~/.lyricvibe/logs/"}


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "cloud_url": CLOUD_URL,
        "library_size": len(local_db.list_tracks(_conn)),
        # Drives UI capability gating. The local pywebview app owns [LV:]
        # writeback (mutagen needs the file) and the native file dialog.
        "mode": "local",
        "capabilities": {"writeback": True, "fileDialog": True},
    }


@app.get("/api/logs")
def logs(tail: int = 200):
    """LOCAL-APP ONLY: return a sanitized tail of the rolling log file (C3).

    Never exposed on the cloud proxy (P0 security — the cloud proxy is
    remote-facing; its logs stay internal; enforced by a negative contract
    test). Each returned line is scrubbed of secrets and home-directory
    prefixes via ``_logging_util.sanitize_log_line`` BEFORE it crosses to the
    UI, so a user copying logs to share never leaks an API key or username.
    The raw on-disk file is untouched (full context stays local).
    """
    try:
        text = LOG_PATH.read_text(encoding="utf-8", errors="replace")
        raw_lines = text.splitlines()
    except FileNotFoundError:
        raw_lines = []
    except Exception:  # never 500 on a log read
        logger.warning("could not read log file %s", LOG_PATH, exc_info=True)
        raw_lines = []
    n = max(0, int(tail))
    tail_lines = raw_lines[-n:] if n else []
    # Display-only path: do not leak the environment-expanded LOG_PATH to the UI.
    return {"lines": [sanitize_log_line(ln) for ln in tail_lines], "path": "~/.lyricvibe/logs/lyricvibe.log"}


@app.get("/")
def index():
    if UI_PATH.exists():
        return FileResponse(str(UI_PATH))
    return JSONResponse({"status": "LyricVibe local — no UI file found"})


# Pure-JS native-drop wiring injected at window start. Deliberately lean: it
# NEVER serializes a DOM event across the bridge (that whole-document
# serialization — currentTarget === document, deep — was the in-app drag
# freeze). It only preventDefaults FILE dragovers (so the OS file drop reaches
# the native Cocoa handler) and reports dropped file NAMES to Api.native_drop;
# in-page element drags carry no 'Files' type and are left untouched, exactly as
# in a plain browser.
NATIVE_DROP_JS = r"""
(function(){
  if (window.__lvNativeDropInstalled) return;
  window.__lvNativeDropInstalled = true;
  function hasFiles(e){
    var t = e && e.dataTransfer && e.dataTransfer.types;
    return !!t && Array.prototype.indexOf.call(t, 'Files') !== -1;
  }
  document.addEventListener('dragover', function(e){
    // FILE drags only: mark the page a drop target so WKWebView routes the OS
    // drop to the native handler. In-page drags fall through to the page's own
    // per-target dragover handlers (sidebar/player/columns), like a browser.
    if (hasFiles(e)) e.preventDefault();
  }, false);
  document.addEventListener('drop', function(e){
    if (!hasFiles(e)) return;          // in-page drop: not ours, do nothing
    e.preventDefault();
    var o = document.getElementById('dropOverlay'); if (o) o.classList.remove('visible');
    var names = [], fs = e.dataTransfer && e.dataTransfer.files;
    if (fs) for (var i = 0; i < fs.length; i++) names.push(fs[i].name);
    if (window.pywebview && window.pywebview.api && window.pywebview.api.native_drop) {
      window.pywebview.api.native_drop(names);   // tiny payload — no DOM serialization
    }
  }, false);
})();
"""


class Api:
    """JS bridge exposed to the webview as ``window.pywebview.api.<method>``.

    The native file dialog is the only reliable local intake — browsers/webviews
    do not expose real absolute file paths on drag-drop. Returned paths are POSTed
    back to the existing ``/api/add`` (which reads tags, classifies via cloud,
    writes [LV:], upserts the Local DB). Nothing here touches files directly.
    """

    def __init__(self) -> None:
        # Set after the window + UI drainer exist (see _launch.configure()). The
        # native file-drop intake needs the server host/port and the UI-event
        # queue; the js_api object is constructed before those, so wire them in.
        self._intake = None  # (host, port, ui_queue) | None

    def configure(self, host: str, port: int, ui_queue) -> None:
        self._intake = (host, port, ui_queue)

    def native_drop(self, names) -> None:
        """Handle a native OS file drop reported from JS with ONLY the file names.

        WHY THIS EXISTS (the freeze fix): we deliberately do NOT register a
        ``drop``/``dragover`` ``DOMEventHandler`` on ``document``. pywebview's
        ``DOMEventHandler`` serializes the WHOLE event for every firing — and a
        drag event's ``currentTarget`` is ``document``, which pywebview walks
        DEEP with ``serialProperties`` (every node carries its full
        ``outerHTML``/``innerHTML``). On the ~1500-row library that is a ~220MB
        JSON string (~4.6s) PER ``dragover`` across the WKWebView bridge, which
        saturates the main thread and froze every in-page drag. A plain browser
        has no such bridge, so it never froze — matching the observed symptom.

        Instead a tiny pure-JS listener (see ``NATIVE_DROP_JS``) sends just the
        dropped file NAMES. The real absolute paths were already captured by the
        Cocoa drag destination (``performDragOperation_`` →
        ``webview.dom._dnd_state['paths']``); match them here and run the same
        bounded-concurrency intake as ``addTracksClick`` OFF the UI thread.
        """
        from webview.dom import _dnd_state
        import urllib.parse

        if not self._intake:
            return
        host, port, ui_queue = self._intake

        raw = _dnd_state.get('paths') or []
        wanted = [str(n) for n in (names or [])]
        paths: list[str] = []
        # O(N) name→path match. This used to be an O(N²) nested scan: for EACH of
        # the N dropped names it copied the whole captured list and ran
        # urllib.parse.unquote() on every entry while searching for the match.
        # At N≈1500 files that is ~2.2M unquote() calls + ~2.2M list-element
        # copies, all on the pywebview bridge thread BEFORE the intake thread is
        # spawned — so for many seconds after the drop NO "Analyzing…" status
        # reached the UI, which reads as the window freezing between drop and the
        # first progress update. Keying the captured basenames once into a dict
        # collapses it to one pass + N O(1) lookups. Semantics are identical to
        # the old remove-on-match loop (covered by
        # test_native_drop_matches_dnd_paths_to_names): each name consumes the
        # first remaining captured file with that basename, matched files drain
        # _dnd_state, and an unmatched-capture fallback covers encoding edge cases.
        from collections import defaultdict, deque
        buckets: dict = defaultdict(deque)  # decoded basename → FIFO of (index, path)
        for i, item in enumerate(raw):
            buckets[urllib.parse.unquote(item[0])].append((i, item[1]))
        matched_idx: set = set()
        for nm in wanted:
            bucket = buckets.get(nm)
            if bucket:
                i, path = bucket.popleft()
                paths.append(path)
                matched_idx.add(i)
        if paths:
            # Consume ONLY the matched files; any captured-but-unmatched entries
            # stay in _dnd_state (mirrors the old list.remove leaving the rest).
            _dnd_state['paths'] = [item for i, item in enumerate(raw)
                                   if i not in matched_idx]
        else:
            # Fallback: the Cocoa layer DID capture paths for this drop but the
            # basenames didn't line up with the JS file names (encoding edge
            # cases). Use what was captured rather than silently dropping the intake.
            paths = [item[1] for item in raw]
            _dnd_state['paths'] = []

        if paths:
            threading.Thread(
                target=_process_dropped_paths,
                args=(paths, host, port, ui_queue),
                daemon=True,
            ).start()
        else:
            ui_queue.emit({"type": "status",
                           "msg": "Native drop did not include local file paths — use + Add Tracks."})

    def pick_tracks(self) -> list:
        import webview
        win = webview.windows[0]
        # pywebview 6.x: create_file_dialog(dialog_type, allow_multiple=,
        # file_types=('Description (*.ext;*.ext)',)). Returns a tuple of paths
        # or None on cancel.
        result = win.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=True,
            file_types=("Audio Files (*.mp3;*.m4a;*.m4p;*.flac;*.wav;*.aif;*.aiff;*.ogg)",),
        )
        return list(result) if result else []

    def pick_folder(self) -> str:
        """Native folder dialog — the dest dir for Export files (copies each
        owned member's real file in unchanged). Returns the chosen absolute
        directory path, or '' on cancel. Browser/webview fallbacks can't pick a
        real folder, so the UI gates this on window.pywebview.api (same as
        pick_tracks)."""
        import webview
        win = webview.windows[0]
        result = win.create_file_dialog(webview.FileDialog.FOLDER)
        if not result:
            return ""
        # pywebview returns a tuple/list of paths or a bare path.
        if isinstance(result, (list, tuple)):
            return str(result[0]) if result else ""
        return str(result)


# Minimum spacing between progressive renders during a drop. Each `progress`
# flush is a full loadLibrary() re-fetch+re-render; at ~5/sec it stays smooth on
# a 1500-row library (the incremental table renderer streams rows) while tracks
# still appear as soon as they are classified. Completions arriving inside a
# window are batched into ONE flush.
PROGRESS_RENDER_MIN_INTERVAL = 0.2


class UIEventQueue:
    """Thread-safe UI-event marshal for desktop worker threads (C-ASYNC).

    Worker threads (e.g. the drag/drop intake loop) emit small event dicts via
    :py:meth:`emit`; a SINGLE drainer (:py:func:`_start_ui_drainer`) applies
    them to the webview. The invariant: **worker code calls ``emit`` only — it
    never builds JS or calls ``evaluate_js`` directly** (that was the freeze:
    N worker threads each firing ``evaluate_js`` while also blocking on
    ``httpx.post``).

    This class is deliberately pure-Python (no ``webview`` import, no
    ``evaluate_js``) so the queue + coalescing logic is unit-testable without a
    pywebview window. The event→JS translation lives in :py:func:`_ui_event_to_js`.

    Event shapes (small payloads):

    * ``{"type": "status",   "msg": "Analyzing i/N — name"}`` — status-bar text
    * ``{"type": "progress", "file_path": "/abs/path"}`` — one track resolved →
      COALESCED + THROTTLED by :py:meth:`drain` (≤ PROGRESS_RENDER_MIN_INTERVAL
      apart) into a single ``{"type":"progress","file_paths":[...]}`` so a burst
      of completions is ONE cheap render, not N stacked full re-renders
    * ``{"type": "added",    "file_path": "/abs/path"}`` — one track resolved;
      NOT coalesced (each is a distinct side-effect) → used where per-track
      rendering is intentional, never during a bulk drop
    * ``{"type": "refresh"}`` — re-fetch the library (e.g. after a failed add)
    * ``{"type": "done",     "ok": n, "total": n, "failed": n, "added": [...]}``
      — end-of-batch: clear status, refresh + mark all added, toast the summary
    """

    def __init__(self):
        self._q = queue.Queue()
        # Throttle state for coalesced `progress` flushes. Held across drain()
        # calls so a burst spanning several ticks still batches to ≤1 render
        # per PROGRESS_RENDER_MIN_INTERVAL. _last_progress_flush is monotonic.
        self._progress_pending: list[str] = []
        self._last_progress_flush = 0.0

    def emit(self, event):
        """Enqueue one UI event (called from worker threads). Non-dict payloads
        are ignored so a malformed worker call can never poison the drainer."""
        if isinstance(event, dict):
            self._q.put(event)

    def drain(self, now=None):
        """Non-blocking: return all currently-queued events in emit order.

        Two coalescing rules:

        * **status** — consecutive identical messages collapse to one (a status
          bar shows only the latest text; back-to-back copies are pure noise).
          Non-status events are never coalesced this way — each is a distinct
          side-effect (locked by test_event_queue_does_not_coalesce_non_status_events).
        * **progress** — these ARE coalesced+throttled: collected into a single
          ``{"type":"progress","file_paths":[...]}`` flushed at most once per
          PROGRESS_RENDER_MIN_INTERVAL, with any held batch folded into a
          terminal ``done`` (which re-renders anyway) so it is never stranded.

        ``now`` (monotonic seconds) is injected by the drainer for deterministic
        throttle testing; it defaults to :func:`time.monotonic`.
        """
        if now is None:
            now = time.monotonic()
        out = []
        while True:
            try:
                ev = self._q.get_nowait()
            except queue.Empty:
                break
            t = ev.get("type")
            if t == "progress":
                fp = ev.get("file_path")
                if fp:
                    self._progress_pending.append(str(fp))
                continue  # never pass raw progress through; flush() batches it
            if (t == "status" and out
                    and out[-1].get("type") == "status"
                    and out[-1].get("msg") == ev.get("msg")):
                continue  # collapse consecutive identical status
            out.append(ev)
        self._flush_progress(out, now)
        return out

    def _flush_progress(self, out, now):
        """Emit at most one coalesced ``progress`` batch into ``out`` per throttle
        window, or fold the batch into a terminal ``done``. No-op when nothing
        is pending. Called only from :py:meth:`drain` after the queue is emptied."""
        if not self._progress_pending:
            return
        paths = self._progress_pending
        # A terminal `done` re-renders + marks its `added` set queued, so fold
        # the held batch in there → zero extra renders at end-of-drop.
        for ev in out:
            if ev.get("type") == "done":
                merged = list(paths)
                for a in ev.get("added", []):
                    if str(a) not in merged:
                        merged.append(str(a))
                ev["added"] = merged
                self._progress_pending = []
                self._last_progress_flush = now
                return
        # Force-flush on `refresh` (so a held batch isn't stranded behind a bare
        # loadLibrary), otherwise respect the throttle window.
        force = any(ev.get("type") == "refresh" for ev in out)
        if force or now - self._last_progress_flush >= PROGRESS_RENDER_MIN_INTERVAL:
            out.append({"type": "progress", "file_paths": list(paths)})
            self._progress_pending = []
            self._last_progress_flush = now


def _ui_event_to_js(event):
    """Translate ONE UI event into the JavaScript the drainer applies.

    This is the SINGLE place desktop worker side-effects become ``evaluate_js``
    payloads — workers emit plain dicts and never touch JS or the window.
    Returns ``""`` for unknown event types (robust no-op).
    """
    t = event.get("type")
    if t == "status":
        return "setStatus(" + json.dumps(event.get("msg", "")) + ");"
    if t == "refresh":
        return "loadLibrary();"
    if t == "progress":
        # Coalesced batch of freshly-classified tracks. Order matters: save the
        # queue list FIRST (no render) so the single loadLibrary() that follows
        # both fetches the new rows AND marks them queued in ONE render set
        # (loadLibrary reads the queue list during its render). This is the
        # progressive-appearance path — cheaper than `added` (one render, not
        # loadLibrary + a separate markAddedTracksQueued render).
        paths = [str(p) for p in event.get("file_paths", [])]
        return ("addPathsToQueueNoRender(" + json.dumps(paths) + ");loadLibrary();")
    if t == "added":
        fp = event.get("file_path")
        if not fp:
            return "loadLibrary();"
        return ("loadLibrary().then(()=>markAddedTracksQueued("
                + json.dumps([str(fp)]) + "));")
    if t == "done":
        ok = int(event.get("ok", 0))
        total = int(event.get("total", 0))
        failed = int(event.get("failed", 0))
        added = [str(a) for a in event.get("added", [])]
        toast_msg = f"Added {ok} of {total} track(s)."
        if failed:
            toast_msg += f" {failed} failed or unsupported."
        return ("setStatus();loadLibrary().then(()=>markAddedTracksQueued("
                + json.dumps(added) + "));toast(" + json.dumps(toast_msg) + ");")
    return ""


def _set_runtime_app_icon(icon_path: Path) -> None:
    """Best-effort macOS runtime app icon for the pywebview desktop shell.

    pywebview's ``start(icon=...)`` is supported by GTK/QT, but not Cocoa. On
    macOS, set the dock/application icon directly if PyObjC/AppKit is available.
    Packaged .app builds should still set their bundle icon separately.
    """
    if sys.platform != "darwin" or not icon_path.exists():
        return
    try:
        from AppKit import NSApplication, NSImage  # type: ignore

        image = NSImage.alloc().initWithContentsOfFile_(str(icon_path))
        if image is not None:
            NSApplication.sharedApplication().setApplicationIconImage_(image)
    except Exception:
        logger.debug("macOS runtime app icon unavailable", exc_info=True)


def _start_ui_drainer(win, ui_queue, tick=0.05):
    """Run ONE background thread that drains ``ui_queue`` and applies each event
    to the webview via ``win.evaluate_js``.

    This is the ONLY desktop call site of ``evaluate_js`` for worker-produced
    events, so UI updates are serialized through a single thread instead of
    firing from arbitrary worker threads. ``evaluate_js`` is thread-safe in
    modern pywebview (it schedules onto the UI thread), but funneling through
    one drainer also gives clean ordering + the coalescing above. If the window
    is gone, ``evaluate_js`` raises and the event is dropped silently (loop
    stays alive as a cheap no-op until the process exits; the thread is a
    daemon). Returns the started ``Thread``.
    """
    def _drain_loop():
        while True:
            for ev in ui_queue.drain():
                code = _ui_event_to_js(ev)
                if not code:
                    continue
                try:
                    win.evaluate_js(code)
                except Exception:
                    # Window closed / webview gone — drop silently (robustness).
                    pass
            time.sleep(tick)

    t = threading.Thread(target=_drain_loop, name="lv-ui-drainer", daemon=True)
    t.start()
    return t


def _process_dropped_paths(paths, host, port, ui_queue):
    """Add real dropped file paths OFF the pywebview UI thread (C-ASYNC).

    Runs on a daemon worker thread spawned by ``Api.native_drop`` and mirrors the
    proven ``+ Add Tracks`` (``addTracksClick``) intake contract: BOUNDED
    CONCURRENCY for the per-track ``/api/add`` classify, progressive STATUS
    updates (cheap — the only thing emitted per track), and a SINGLE batched
    reconcile (``done``) after the pool drains.

    It deliberately does NOT emit a per-track ``added`` event. ``added`` maps
    (via :py:func:`_ui_event_to_js`) to a full ``loadLibrary()`` + 5-component
    render (~1s at 1500+ rows) on the UI thread, and the marshal's contract is
    that non-status events are NEVER coalesced (each is a distinct side-effect),
    so N ``added`` events would re-freeze the window with N stacked full renders
    — the same class of bug as the original on-UI-thread ``httpx`` loop, just
    relocated to the reconcile.

    Instead each success emits a ``progress`` event, which ``UIEventQueue`` DOES
    coalesce + throttle (≤ ~5 renders/sec, with any held batch folded into the
    terminal ``done``). That gives progressive appearance — a track shows up the
    moment it is classified — without N full renders. The classify stays off the
    UI thread (C-ASYNC); the reconcile still happens once via ``done``.

    SQLite access is concurrency-safe (``local_db.connect`` uses
    ``check_same_thread=False`` + a module ``_LOCK``), and ``addTracksClick``
    already issues ``ADD_CONCURRENCY=4`` concurrent ``/api/add`` calls through
    this same endpoint, so this matches the existing, working load. pywebview
    exposes each dropped file's absolute path as ``pywebviewFullPath``.
    """
    from concurrent.futures import ThreadPoolExecutor

    base = f"http://{host}:{port}"
    total = len(paths)
    added: list[str] = []
    counters = {"i": 0, "ok": 0, "failed": 0}
    lock = threading.Lock()

    def _one(fp):
        ok = False
        name = "?"
        try:
            name = str(fp).replace("\\", "/").rsplit("/", 1)[-1]
            r = httpx.post(f"{base}/api/add",
                           json={"file_path": fp, "writeback": False},
                           timeout=120)
            ok = r.status_code == 200
        except Exception:
            logger.warning("drop /api/add failed for %s", fp, exc_info=True)
        with lock:
            counters["i"] += 1
            i = counters["i"]
            if ok:
                counters["ok"] += 1
                added.append(str(fp))
            else:
                counters["failed"] += 1
        # PROGRESSIVE APPEARANCE: the moment a track is classified + persisted it
        # is reportable to the UI, not held until the whole batch drains. Emit a
        # lightweight `progress` event per success; UIEventQueue coalesces+throttles
        # these (see UIEventQueue.drain) so a burst of completions becomes ONE
        # cheap render, never N stacked full re-renders (the old batch-only `done`
        # left every dropped track invisible until the last /api/add returned).
        if ok:
            ui_queue.emit({"type": "progress", "file_path": str(fp)})
        ui_queue.emit({"type": "status", "msg": f"Analyzing {i}/{total} — {name}"})
        return ok

    # Bounded concurrency (parity with the JS ADD_CONCURRENCY=4). ex.map runs the
    # workers concurrently and blocks this (off-UI) thread until all settle, so
    # reading `counters` after the `with` block is race-free. _one swallows its
    # own exceptions, so iteration never raises and the terminal `done` always
    # emits (the UI never hangs on a stale "Analyzing…" status).
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="lv-drop") as ex:
        list(ex.map(_one, paths))

    ui_queue.emit({"type": "done", "ok": counters["ok"], "total": total,
                   "failed": counters["failed"], "added": added})


def _launch(host: str = "127.0.0.1", port: int = 8001) -> None:
    """Run the local server in a background thread and open a pywebview window.

    External file drag-and-drop is captured NATIVELY: the Cocoa drag destination
    records each dropped file's real absolute path in ``webview.dom._dnd_state``,
    and a lean pure-JS listener (``NATIVE_DROP_JS``) hands Python just the file
    names so ``Api.native_drop`` can match them — no library root, files from any
    folder, and crucially NO whole-DOM serialization per drag event (that was the
    in-app-drag freeze). The hidden-file-input / jsmediatags path in the UI remains
    as a fallback for non-pywebview contexts (e.g. browser testing).
    """
    import threading
    import uvicorn
    import webview

    threading.Thread(
        target=lambda: uvicorn.run(app, host=host, port=port, log_level="error"),
        daemon=True,
    ).start()
    api = Api()
    win = webview.create_window("LyricVibe", f"http://{host}:{port}/", width=1440,
                                height=900, js_api=api)

    # C-ASYNC: one UI-event marshal for the lifetime of the window. Worker
    # threads emit events; a single drainer (_start_ui_drainer) applies them via
    # evaluate_js from ONE thread — workers never call evaluate_js directly.
    ui_queue = UIEventQueue()
    _start_ui_drainer(win, ui_queue)
    api.configure(host, port, ui_queue)  # native_drop intake needs host/port + queue

    def _safe_js(code: str) -> None:
        try:
            win.evaluate_js(code)
        except Exception:
            pass

    def _bind_native_drop(window):
        _set_runtime_app_icon(APP_ICON_PATH)

        # FREEZE FIX: do NOT use pywebview's document-level dragover/drop
        # DOMEventHandler. Each firing serializes the WHOLE event, and a drag
        # event's currentTarget is `document`, which pywebview walks deep with
        # serialProperties (every node's full outerHTML/innerHTML). On the
        # ~1500-row library that is ~220MB / ~4.6s PER dragover across the
        # WKWebView bridge → main thread saturated → every in-page drag froze.
        # (Browsers have no bridge, so they never froze — the exact symptom.)
        #
        # Instead bind tiny pure-JS listeners: dragover preventDefault() ONLY for
        # external FILE drags (so WKWebView still routes the OS file drop to the
        # native Cocoa handler; in-page element drags are left completely alone,
        # exactly like a browser), and on a file drop hand Python just the file
        # NAMES. The real absolute paths were already captured by the Cocoa drag
        # destination into _dnd_state['paths']; Api.native_drop matches them.
        try:
            from webview.dom import _dnd_state
            # performDragOperation_ (cocoa.py) only reads the drop pasteboard when
            # _dnd_state['num_listeners'] > 0 — normally bumped by registering a
            # 'drop' DOMEventHandler. We bump it directly since we intentionally
            # register none (that handler's per-event serialization was the bug).
            _dnd_state['num_listeners'] += 1
            window.evaluate_js(NATIVE_DROP_JS)
            window.evaluate_js("window.__lyricVibeNativeDropReady=true;")
        except Exception as e:  # native intake unavailable — JS must not synthesize local paths
            logger.warning("native drop binding unavailable: %s", e)
            _safe_js(
                "setStatus('Native drop binding unavailable — use + Add Tracks.');"
                "toast('Native desktop drop is unavailable in this runtime. Use + Add Tracks.');"
            )

    webview.start(
        _bind_native_drop,
        win,
        icon=str(APP_ICON_PATH) if APP_ICON_PATH.exists() else None,
    )


if __name__ == "__main__":
    _launch()
