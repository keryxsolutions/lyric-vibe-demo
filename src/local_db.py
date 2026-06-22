"""
LyricVibe Local DB — the DJ's library (per-user, on their machine).

Keyed by ``file_path``. Holds identity + derived tags (synced from the cloud) +
local state (added_at, lv_written). **Files/audio are NEVER stored here** — only
metadata. This is the per-user companion to the shared server DB.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional

DEFAULT_PATH = Path.home() / ".lyricvibe" / "library.sqlite"
_LOCK = threading.Lock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS library (
    file_path           TEXT PRIMARY KEY,
    commontrack_id      INTEGER,
    variant_kind        TEXT,
    artist              TEXT,
    title               TEXT,
    isrc                TEXT,
    explicit_level      TEXT,
    faith               TEXT,
    vibes               TEXT,
    atomic_tags         TEXT,
    lv_block            TEXT,
    rating_audience     TEXT,
    referenced_religions TEXT,
    reasons             TEXT,
    added_at            TEXT,
    lv_written          INTEGER DEFAULT 0,
    album               TEXT,
    year                TEXT,
    genre               TEXT,
    duration            REAL,
    bpm                 TEXT,
    musical_key         TEXT,
    energy              TEXT,
    rating              INTEGER,
    composer            TEXT,
    comment             TEXT,
    bitrate             INTEGER,
    sample_rate         INTEGER,
    file_size           INTEGER,
    file_type            TEXT,
    remix                TEXT,
    volume               TEXT,
    grouping             TEXT,
    label                TEXT,
    match_status         TEXT,
    matched_artist      TEXT,
    matched_title       TEXT,
    confidence_band     TEXT,
    has_lyrics          INTEGER,
    variant_recovered   INTEGER,
    match_attempted_json TEXT
);

CREATE TABLE IF NOT EXISTS custom_vibes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    icon            TEXT,
    additive_tags   TEXT,
    exclude_tags    TEXT,
    description     TEXT,
    enabled         INTEGER DEFAULT 1,
    created_at      TEXT
);

CREATE TABLE IF NOT EXISTS library_column_layouts (
    view_profile        TEXT PRIMARY KEY,
    visible_json        TEXT,
    column_order_json   TEXT,
    widths_json         TEXT
);

CREATE TABLE IF NOT EXISTS ui_json_configs (
    kind            TEXT PRIMARY KEY,
    payload_json    TEXT NOT NULL
);

-- Stream C: Musixmatch album cover fallback for art-less tracks. The cover URL
-- is remembered here at classify time; the bytes are fetched lazily on the first
-- /api/cover miss and cached so subsequent requests never re-hit the CDN.
-- Licensing: local-only display cache (user-confirmed); keyed by commontrack_id
-- so DJ-pool variants of the same recording share one cover. Embedded artwork is
-- ALWAYS served first by /api/cover — this only fills tracks that would 404.
CREATE TABLE IF NOT EXISTS cover_cache (
    commontrack_id   INTEGER PRIMARY KEY,
    cover_url        TEXT,
    art_bytes        BLOB,
    mime             TEXT,
    fetched_at       TEXT
);

CREATE TABLE IF NOT EXISTS playlists (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    icon        TEXT,
    created_at  TEXT,
    position    INTEGER DEFAULT 0
);

-- Membership is keyed by file_path (the library row's PK) — NOT commontrack_id,
-- so clean/dirty variants of the same recording are distinct members and
-- membership survives re-match/re-add (upsert keys on file_path). file_path is
-- a real local path for OWNED tracks, or a synthetic drop:/chart: path for
-- UNOWNED (file-less) tracks. No FK enforcement (SQLite); cascade is app code
-- (delete_playlist deletes members first). The composite PK allows DUPLICATES
-- (same file_path at distinct positions) — Remove duplicates keeps MIN(position).
CREATE TABLE IF NOT EXISTS playlist_members (
    playlist_id  INTEGER NOT NULL,
    file_path    TEXT NOT NULL,
    position     INTEGER NOT NULL,
    added_at     TEXT,
    PRIMARY KEY (playlist_id, file_path, position)
);
"""

# Columns added after the initial schema. SQLite has no ADD COLUMN IF NOT EXISTS,
# so each statement is tried individually and the "duplicate column name" error
# is swallowed — idempotent across versions / existing DBs. NOTE: the column is
# `musical_key`, not `key` (key is a SQL reserved word); `_row()` exposes it under
# the JSON key `key` for adapter compatibility.
_MIGRATIONS = [
    "ALTER TABLE library ADD COLUMN album TEXT",
    "ALTER TABLE library ADD COLUMN year TEXT",
    "ALTER TABLE library ADD COLUMN genre TEXT",
    "ALTER TABLE library ADD COLUMN duration REAL",
    "ALTER TABLE library ADD COLUMN bpm TEXT",
    "ALTER TABLE library ADD COLUMN musical_key TEXT",
    "ALTER TABLE library ADD COLUMN energy TEXT",
    "ALTER TABLE library ADD COLUMN rating INTEGER",
    "ALTER TABLE library ADD COLUMN composer TEXT",
    "ALTER TABLE library ADD COLUMN comment TEXT",
    "ALTER TABLE library ADD COLUMN bitrate INTEGER",
    "ALTER TABLE library ADD COLUMN sample_rate INTEGER",
    "ALTER TABLE library ADD COLUMN file_size INTEGER",
    "ALTER TABLE library ADD COLUMN file_type TEXT",
    "ALTER TABLE library ADD COLUMN remix TEXT",
    "ALTER TABLE library ADD COLUMN volume TEXT",
    "ALTER TABLE library ADD COLUMN grouping TEXT",
    "ALTER TABLE library ADD COLUMN label TEXT",
    "ALTER TABLE library ADD COLUMN match_status TEXT",
    "ALTER TABLE library ADD COLUMN matched_artist TEXT",
    "ALTER TABLE library ADD COLUMN matched_title TEXT",
    "ALTER TABLE library ADD COLUMN confidence_band TEXT",
    "ALTER TABLE library ADD COLUMN has_lyrics INTEGER",
    "ALTER TABLE library ADD COLUMN variant_recovered INTEGER",
    "ALTER TABLE library ADD COLUMN match_attempted_json TEXT",
    "ALTER TABLE library ADD COLUMN moods_json TEXT",
    "ALTER TABLE library ADD COLUMN themes_json TEXT",
    "ALTER TABLE library_column_layouts ADD COLUMN widths_json TEXT",
]


def _migrate(conn: sqlite3.Connection) -> None:
    for stmt in _MIGRATIONS:
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError as e:
            if "duplicate column" not in str(e).lower():
                raise
    conn.commit()


def connect(path: Optional[str] = None) -> sqlite3.Connection:
    p = Path(path) if path else DEFAULT_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    _migrate(conn)
    return conn


def upsert(conn: sqlite3.Connection, file_path: str, derived: dict, lv_written: bool = False) -> None:
    with _LOCK:
        now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        # `derived` carries derived tags + DJ metadata + the match info from the
        # cloud classify response (match.{matched_artist,matched_title,
        # confidence_band,has_lyrics,variant_recovered}). Match info is derived
        # identity (spec §10-safe to persist — it is not raw analysis/lyrics).
        m = derived.get("match") or {}
        conn.execute(
            """INSERT OR REPLACE INTO library
               (file_path, commontrack_id, variant_kind, artist, title, isrc,
                explicit_level, faith, vibes, atomic_tags, lv_block, rating_audience,
                referenced_religions, reasons, added_at, lv_written,
                album, year, genre, duration, bpm, musical_key, energy, rating,
                composer, comment, bitrate, sample_rate, file_size, file_type, remix, volume,
                grouping, label,
                match_status, matched_artist, matched_title, confidence_band, has_lyrics, variant_recovered,
                match_attempted_json, moods_json, themes_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,COALESCE(
                   (SELECT added_at FROM library WHERE file_path=?), ?),?,
                   ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (file_path, derived.get("commontrack_id"),
             "clean" if derived.get("lyric_variant_kind") == "clean" else "original",
             derived.get("artist"), derived.get("title"), derived.get("isrc"),
             derived.get("explicit_level"), json.dumps(derived.get("faith") or []),
             json.dumps(derived.get("vibes") or []), json.dumps(derived.get("atomic_tags") or []),
             derived.get("lv_block"), derived.get("rating_audience"),
             json.dumps(derived.get("referenced_religions") or []),
             json.dumps(derived.get("reasons") or []),
             file_path, now, 1 if lv_written else 0,
             derived.get("album"), derived.get("year"), derived.get("genre"),
             derived.get("duration"), derived.get("bpm"), derived.get("key"),
             derived.get("energy"), derived.get("rating"),
             derived.get("composer"), derived.get("comment"), derived.get("bitrate"),
             derived.get("sample_rate"), derived.get("file_size"), derived.get("file_type"),
             derived.get("remix"), derived.get("volume"),
             derived.get("grouping"), derived.get("label"),
             m.get("status"), m.get("matched_artist"), m.get("matched_title"), m.get("confidence_band"),
             m.get("has_lyrics"), 1 if m.get("variant_recovered") else 0,
             json.dumps(m.get("attempted")) if m.get("attempted") else None,
             json.dumps(derived.get("moods") or []), json.dumps(derived.get("themes") or [])),
        )
        conn.commit()


def _row(r: sqlite3.Row) -> dict:
    return {
        "file_path": r["file_path"], "commontrack_id": r["commontrack_id"],
        "variant_kind": r["variant_kind"], "artist": r["artist"], "title": r["title"],
        "isrc": r["isrc"], "explicit_level": r["explicit_level"],
        "faith": json.loads(r["faith"] or "[]"), "vibes": json.loads(r["vibes"] or "[]"),
        "atomic_tags": json.loads(r["atomic_tags"] or "[]"), "lv_block": r["lv_block"],
        "rating_audience": r["rating_audience"],
        "referenced_religions": json.loads(r["referenced_religions"] or "[]"),
        "reasons": json.loads(r["reasons"] or "[]"), "added_at": r["added_at"],
        "lv_written": r["lv_written"],
        # DJ metadata. Exposed under `key` (not `musical_key`) so the UI adapter
        # matches the track shape the mock data used.
        "album": r["album"], "year": r["year"], "genre": r["genre"],
        "duration": r["duration"], "bpm": r["bpm"], "key": r["musical_key"],
        "energy": r["energy"], "rating": r["rating"],
        "composer": r["composer"], "comment": r["comment"],
        "bitrate": r["bitrate"], "sampleRate": r["sample_rate"],
        "fileSize": r["file_size"], "fileType": r["file_type"],
        "remix": r["remix"], "volume": r["volume"],
        "grouping": r["grouping"], "label": r["label"],
        "moods": json.loads(r["moods_json"] or "[]"),
        "themes": json.loads(r["themes_json"] or "[]"),
        # Match info (derived identity) for the Track Match panel.
        "match": {
            "status": r["match_status"],
            "matched_artist": r["matched_artist"], "matched_title": r["matched_title"],
            "confidence_band": r["confidence_band"], "has_lyrics": r["has_lyrics"],
            "variant_recovered": bool(r["variant_recovered"]) if r["variant_recovered"] else False,
            "attempted": json.loads(r["match_attempted_json"] or "null"),
        },
    }


def get(conn: sqlite3.Connection, file_path: str) -> Optional[dict]:
    with _LOCK:
        r = conn.execute("SELECT * FROM library WHERE file_path=?", (file_path,)).fetchone()
        return _row(r) if r else None


# Logical field name -> library column (C-WRITEBACK partial updates). List/struct
# fields are JSON-encoded to match how upsert()/_row() round-trip them.
_FIELD_COLUMN = {
    "rating": "rating",
    "vibes": "vibes",
    "moods": "moods_json",
    "themes": "themes_json",
}


def update_fields(conn: sqlite3.Connection, file_path: str, fields: dict) -> bool:
    """Partial column update for a library row (C-WRITEBACK). Maps logical field
    names to columns and JSON-encodes the list fields (vibes/moods/themes). Only
    the supplied fields are touched; unmentioned columns are preserved. Returns
    True if a matching row was updated. Used for the synchronous DB write that
    precedes any debounced file write."""
    if not fields:
        return False
    col_values = {}
    for field, value in fields.items():
        col = _FIELD_COLUMN.get(field)
        if col is None:
            continue  # unknown field — ignored (per-field policy enforced by caller)
        if field in ("vibes", "moods", "themes"):
            col_values[col] = json.dumps(value if value is not None else [])
        else:
            col_values[col] = value
    if not col_values:
        return False
    assignments = ", ".join(f"{col}=?" for col in col_values)
    params = list(col_values.values()) + [file_path]
    with _LOCK:
        cur = conn.execute(
            f"UPDATE library SET {assignments} WHERE file_path=?", params)
        conn.commit()
        return cur.rowcount > 0


def list_tracks(conn: sqlite3.Connection) -> list[dict]:
    with _LOCK:
        return [_row(r) for r in conn.execute("SELECT * FROM library ORDER BY artist, title")]


def delete(conn: sqlite3.Connection, file_path: str) -> bool:
    """Remove a track from the local library by file_path. Returns True if a row
    was deleted. Does NOT touch the audio file — only the library metadata row."""
    with _LOCK:
        cur = conn.execute("DELETE FROM library WHERE file_path=?", (file_path,))
        conn.commit()
        return cur.rowcount > 0


# ── Custom vibes (user-defined filter presets) ────────────────────────────────
def list_custom_vibes(conn: sqlite3.Connection) -> list[dict]:
    with _LOCK:
        out = []
        for r in conn.execute("SELECT * FROM custom_vibes ORDER BY id"):
            out.append({
                "id": r["id"], "name": r["name"], "icon": r["icon"],
                "additive_tags": json.loads(r["additive_tags"] or "[]"),
                "exclude_tags": json.loads(r["exclude_tags"] or "[]"),
                "description": r["description"],
                "enabled": bool(r["enabled"]) if r["enabled"] is not None else True,
                "created_at": r["created_at"],
            })
        return out


def upsert_custom_vibe(conn: sqlite3.Connection, vibe: dict) -> int:
    """Insert or update a custom vibe by id. Returns the vibe id."""
    with _LOCK:
        now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        vid = vibe.get("id")
        name = vibe.get("name")
        icon = vibe.get("icon")
        additive = json.dumps(vibe.get("additive_tags") or [])
        exclude = json.dumps(vibe.get("exclude_tags") or [])
        description = vibe.get("description")
        enabled = 1 if vibe.get("enabled", True) else 0
        if vid:
            conn.execute(
                """UPDATE custom_vibes SET name=?, icon=?, additive_tags=?, exclude_tags=?,
                   description=?, enabled=? WHERE id=?""",
                (name, icon, additive, exclude, description, enabled, vid),
            )
        else:
            cur = conn.execute(
                """INSERT INTO custom_vibes
                   (name, icon, additive_tags, exclude_tags, description, enabled, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (name, icon, additive, exclude, description, enabled, now),
            )
            vid = cur.lastrowid
        conn.commit()
        return vid


def delete_custom_vibe(conn: sqlite3.Connection, id: int) -> bool:
    with _LOCK:
        cur = conn.execute("DELETE FROM custom_vibes WHERE id=?", (id,))
        conn.commit()
        return cur.rowcount > 0


# ── Per-view column layouts (visible columns + ordering) ──────────────────────
def get_column_layout(conn: sqlite3.Connection, view_profile: str) -> Optional[dict]:
    with _LOCK:
        r = conn.execute(
            "SELECT visible_json, column_order_json, widths_json FROM library_column_layouts WHERE view_profile=?",
            (view_profile,),
        ).fetchone()
        if not r:
            return None
        return {
            "visible": json.loads(r["visible_json"] or "[]"),
            "column_order": json.loads(r["column_order_json"] or "[]"),
            "widths": json.loads(r["widths_json"] or "{}"),
        }


def set_column_layout(conn: sqlite3.Connection, view_profile: str, visible: list, column_order: list, widths: Optional[dict] = None) -> None:
    with _LOCK:
        conn.execute(
            """INSERT OR REPLACE INTO library_column_layouts
               (view_profile, visible_json, column_order_json, widths_json)
               VALUES (?,?,?,?)""",
            (view_profile, json.dumps(visible or []), json.dumps(column_order or []), json.dumps(widths or {})),
        )
        conn.commit()


# ── Generic local UI JSON preferences (chart config, sidebar order) ───────────
def get_ui_config(conn: sqlite3.Connection, kind: str):
    with _LOCK:
        r = conn.execute("SELECT payload_json FROM ui_json_configs WHERE kind=?", (kind,)).fetchone()
        if not r:
            return None
        try:
            return json.loads(r["payload_json"] or "null")
        except json.JSONDecodeError:
            return None


def set_ui_config(conn: sqlite3.Connection, kind: str, payload) -> None:
    with _LOCK:
        conn.execute(
            "INSERT OR REPLACE INTO ui_json_configs (kind, payload_json) VALUES (?,?)",
            (kind, json.dumps(payload if payload is not None else {})),
        )
        conn.commit()


# ── Cover-art cache (Stream C: MM album art for art-less tracks) ──────────────
# Embedded art is always served first by /api/cover; this cache is the fallback.
# Flow: classify-time set_cover_url() remembers the URL (bytes NULL) → first
# /api/cover miss fetches + set_cover_bytes() caches the image → served from
# cache thereafter. Keyed by commontrack_id (one cover per recording).
def set_cover_url(conn: sqlite3.Connection, commontrack_id: int, cover_url: str) -> None:
    """Remember the Musixmatch cover URL for a matched track. Preserves any
    already-fetched bytes (only fills cover_url). Called at classify time."""
    with _LOCK:
        conn.execute(
            """INSERT INTO cover_cache (commontrack_id, cover_url)
               VALUES (?, ?)
               ON CONFLICT(commontrack_id) DO UPDATE SET cover_url=excluded.cover_url""",
            (commontrack_id, cover_url),
        )
        conn.commit()


def get_cover(conn: sqlite3.Connection, commontrack_id: int) -> Optional[dict]:
    """Return the cached cover row {cover_url, art_bytes, mime} or None."""
    with _LOCK:
        r = conn.execute(
            "SELECT cover_url, art_bytes, mime FROM cover_cache WHERE commontrack_id=?",
            (commontrack_id,),
        ).fetchone()
        if not r:
            return None
        return {"cover_url": r["cover_url"], "art_bytes": r["art_bytes"], "mime": r["mime"]}


def set_cover_bytes(conn: sqlite3.Connection, commontrack_id: int, blob: bytes, mime: str) -> None:
    """Cache fetched cover-art bytes (lazy, on first /api/cover miss)."""
    with _LOCK:
        now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        conn.execute(
            """INSERT INTO cover_cache (commontrack_id, art_bytes, mime, fetched_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(commontrack_id) DO UPDATE SET
                   art_bytes=excluded.art_bytes, mime=excluded.mime,
                   fetched_at=excluded.fetched_at""",
            (commontrack_id, blob, mime, now),
        )
        conn.commit()


# ── Playlists (user-curated, local-plane only; never touches the cloud) ───────
# Schema tables `playlists` + `playlist_members` are created in _SCHEMA above.
# Membership keys on file_path (real path OR synthetic drop:/chart:), allowing
# duplicates at distinct positions. Cascade is app code: delete_playlist removes
# members first; library rows are NEVER touched by these helpers.
def list_playlists(conn: sqlite3.Connection) -> list[dict]:
    """All playlists ordered by (position, id): id/name/icon/created_at/position."""
    with _LOCK:
        return [
            {"id": r["id"], "name": r["name"], "icon": r["icon"],
             "created_at": r["created_at"], "position": r["position"]}
            for r in conn.execute("SELECT * FROM playlists ORDER BY position, id")
        ]


def create_playlist(conn: sqlite3.Connection, name: str, icon: Optional[str] = None) -> int:
    """Insert a playlist; position = COALESCE(MAX(position),0)+1 (appends last).
    Returns the new playlist id."""
    with _LOCK:
        now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        cur = conn.execute(
            "INSERT INTO playlists (name, icon, created_at, position) "
            "VALUES (?,?,?, COALESCE((SELECT MAX(position) FROM playlists),0)+1)",
            (name, icon, now),
        )
        conn.commit()
        return cur.lastrowid


def rename_playlist(conn: sqlite3.Connection, id: int, name: str, icon: Optional[str] = None) -> bool:
    """Update a playlist's name (always) and icon (only when not None). Returns
    True if a row was updated."""
    with _LOCK:
        if icon is None:
            cur = conn.execute("UPDATE playlists SET name=? WHERE id=?", (name, id))
        else:
            cur = conn.execute("UPDATE playlists SET name=?, icon=? WHERE id=?", (name, icon, id))
        conn.commit()
        return cur.rowcount > 0


def delete_playlist(conn: sqlite3.Connection, id: int) -> bool:
    """Cascade-delete: remove all members FIRST, then the playlist. The `library`
    table is NEVER touched (membership and library rows are independent).
    Returns True if a playlist row was deleted."""
    with _LOCK:
        conn.execute("DELETE FROM playlist_members WHERE playlist_id=?", (id,))
        cur = conn.execute("DELETE FROM playlists WHERE id=?", (id,))
        conn.commit()
        return cur.rowcount > 0


def list_members(conn: sqlite3.Connection, playlist_id: int) -> list[dict]:
    """Members of a playlist ordered by position: file_path/position/added_at."""
    with _LOCK:
        return [
            {"file_path": r["file_path"], "position": r["position"], "added_at": r["added_at"]}
            for r in conn.execute(
                "SELECT file_path, position, added_at FROM playlist_members "
                "WHERE playlist_id=? ORDER BY position", (playlist_id,))
        ]


def add_member(conn: sqlite3.Connection, playlist_id: int, file_path: str) -> None:
    """Append a member at position MAX(position)+1 (0-based; first member → 0).
    DUPLICATES are allowed: the same file_path added twice gets distinct
    positions (the PK is (playlist_id, file_path, position))."""
    with _LOCK:
        now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        row = conn.execute(
            "SELECT MAX(position) AS m FROM playlist_members WHERE playlist_id=?",
            (playlist_id,)).fetchone()
        pos = (row["m"] + 1) if (row and row["m"] is not None) else 0
        conn.execute(
            "INSERT INTO playlist_members (playlist_id, file_path, position, added_at) "
            "VALUES (?,?,?,?)", (playlist_id, file_path, pos, now))
        conn.commit()


def remove_member(conn: sqlite3.Connection, playlist_id: int, file_path: str, position: int) -> bool:
    """Remove one member identified by (playlist_id, file_path, position) — the
    position disambiguates duplicates. Returns True if a row was deleted."""
    with _LOCK:
        cur = conn.execute(
            "DELETE FROM playlist_members WHERE playlist_id=? AND file_path=? AND position=?",
            (playlist_id, file_path, position))
        conn.commit()
        return cur.rowcount > 0


def reorder_members(conn: sqlite3.Connection, playlist_id: int, ordered_file_paths: list) -> None:
    """Rewrite member positions to a clean 0..n-1 sequence in the given order.

    ordered_file_paths: list[str] — the desired order of file_paths; each
    member's new position is its index in this list. The list should enumerate
    the playlist's members; any members present but missing from the list are
    preserved and appended after the listed ones (in their prior relative order)
    so no row is ever lost. Duplicate file_paths are supported: each occurrence
    consumes the next position, keeping the PK unique. A two-phase negative-temp
    rewrite avoids PK collisions mid-update.
    """
    with _LOCK:
        rows = conn.execute(
            "SELECT file_path, position FROM playlist_members WHERE playlist_id=? ORDER BY position",
            (playlist_id,)).fetchall()
        if not rows:
            return
        # Phase 1: park every row at a unique negative temp position keyed by its
        # current (file_path, position) identity.
        for i, r in enumerate(rows):
            conn.execute(
                "UPDATE playlist_members SET position=? "
                "WHERE playlist_id=? AND file_path=? AND position=?",
                (-(i + 1), playlist_id, r["file_path"], r["position"]))
        # Phase 2: build the final order. Each file_path in the desired list
        # consumes its parked rows in ascending parked-position order (stable for
        # duplicates); remaining parked rows are appended in parked order.
        parked = conn.execute(
            "SELECT file_path, position FROM playlist_members "
            "WHERE playlist_id=? AND position < 0 ORDER BY position",
            (playlist_id,)).fetchall()
        avail = {}  # file_path -> [parked positions ascending]
        for r in parked:
            avail.setdefault(r["file_path"], []).append(r["position"])
        final = []  # (file_path, src_parked_position)
        for fp in ordered_file_paths:
            lst = avail.get(fp)
            if lst:
                final.append((fp, lst.pop(0)))
        consumed = {src for _, src in final}
        for r in parked:
            if r["position"] not in consumed:
                final.append((r["file_path"], r["position"]))
        for new_pos, (fp, src_pos) in enumerate(final):
            conn.execute(
                "UPDATE playlist_members SET position=? "
                "WHERE playlist_id=? AND file_path=? AND position=?",
                (new_pos, playlist_id, fp, src_pos))
        conn.commit()


def remove_duplicates(conn: sqlite3.Connection, playlist_id: int) -> int:
    """Delete duplicate members within a playlist, keeping the first occurrence of
    each file_path (the one at MIN(position)). Returns the number of rows removed.
    A playlist with no duplicates returns 0 and changes nothing."""
    with _LOCK:
        cur = conn.execute(
            "DELETE FROM playlist_members WHERE rowid IN ("
            "  SELECT pm.rowid FROM playlist_members AS pm"
            "  WHERE pm.playlist_id=?"
            "    AND pm.position > ("
            "      SELECT MIN(p2.position) FROM playlist_members AS p2"
            "      WHERE p2.playlist_id=? AND p2.file_path=pm.file_path"
            "    )"
            ") AND playlist_id=?",
            (playlist_id, playlist_id, playlist_id))
        conn.commit()
        return cur.rowcount
