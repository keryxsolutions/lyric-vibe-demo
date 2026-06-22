"""
LyricVibe Server DB — shared derived-metadata corpus (cloud).

Stores **derived tags only** for every track any user has ever added — vibes,
explicit_level, faith, the ``[LV:]`` block, atomic_tags, identity. Per spec §10 /
LEGAL: it does NOT store raw analysis, moods, moderation scores, rating text, or
lyrics (those are fetched live, session-only, for the detail view). This is the
product's own derived output, not Musixmatch-proprietary content.

Keyed by ``(commontrack_id, variant_kind)`` — the §6.7 clean-adjustment produces a
different classification for a clean pool edit vs the dirty original of the same
song, so the cache must distinguish them.

This is the cloud/shared DB. The per-user Local DB (their library, file paths,
sessions) lives in the local app — see architecture-and-staging memory.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "test_data" / "server_db.sqlite"

# Serialize writes across FastAPI worker threads (connection is check_same_thread=False).
_LOCK = threading.Lock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
    commontrack_id      INTEGER NOT NULL,
    variant_kind        TEXT    NOT NULL,   -- 'original' | 'clean'
    isrc                TEXT,
    artist              TEXT,
    title               TEXT,
    track_rating        INTEGER,
    explicit_level      TEXT,
    faith               TEXT,               -- JSON list
    vibes               TEXT,               -- JSON list
    atomic_tags         TEXT,               -- JSON list
    lv_block            TEXT,
    reasons             TEXT,               -- JSON list
    rating_audience     TEXT,
    referenced_religions TEXT,              -- JSON list
    first_seen          TEXT,
    times_served        INTEGER DEFAULT 0,
    PRIMARY KEY (commontrack_id, variant_kind)
)
"""


def _vk(variant_kind: Optional[str]) -> str:
    """Normalize variant kind to the cache key. Only 'clean' is distinct."""
    return "clean" if variant_kind == "clean" else "original"


def connect(path: Optional[str] = None) -> sqlite3.Connection:
    p = Path(path) if path else DEFAULT_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False: the connection is created at app import but FastAPI
    # runs endpoints in a threadpool. Writes are serialized via _LOCK.
    conn = sqlite3.connect(str(p), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def _row_to_derived(r: sqlite3.Row) -> dict:
    return {
        "commontrack_id": r["commontrack_id"],
        "variant_kind": r["variant_kind"],
        "isrc": r["isrc"],
        "artist": r["artist"],
        "title": r["title"],
        "track_rating": r["track_rating"],
        "explicit_level": r["explicit_level"],
        "faith": json.loads(r["faith"] or "[]"),
        "vibes": json.loads(r["vibes"] or "[]"),
        "atomic_tags": json.loads(r["atomic_tags"] or "[]"),
        "lv_block": r["lv_block"],
        "reasons": json.loads(r["reasons"] or "[]"),
        "rating_audience": r["rating_audience"],
        "referenced_religions": json.loads(r["referenced_religions"] or "[]"),
        "lyric_variant_kind": "clean" if r["variant_kind"] == "clean" else None,
        "first_seen": r["first_seen"],
        "times_served": r["times_served"],
    }


def get(conn: sqlite3.Connection, commontrack_id: int, variant_kind: Optional[str]) -> Optional[dict]:
    # Serialized under _LOCK: the cloud app shares ONE connection across FastAPI
    # worker threads (check_same_thread=False). sqlite3 connections are not safe
    # for concurrent use — overlapping execute() calls raise sqlite3.InterfaceError
    # (Issues 7 / spec S14). check_same_thread=False only drops the thread-identity
    # check; it does not serialize. ALL connection access (read + write) must go
    # through _LOCK; previously this read was unlocked, racing increment_served/put.
    with _LOCK:
        r = conn.execute(
            "SELECT * FROM tracks WHERE commontrack_id=? AND variant_kind=?",
            (commontrack_id, _vk(variant_kind)),
        ).fetchone()
    return _row_to_derived(r) if r else None


def put(conn: sqlite3.Connection, d: dict) -> None:
    """Upsert a derived record. Preserves first_seen; increments times_served on re-put."""
    with _LOCK:
        cid = d["commontrack_id"]
        vk = _vk(d.get("lyric_variant_kind"))
        now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        existing = conn.execute(
            "SELECT first_seen, times_served FROM tracks WHERE commontrack_id=? AND variant_kind=?",
            (cid, vk),
        ).fetchone()
        first_seen = existing["first_seen"] if existing else now
        served = (existing["times_served"] if existing else 0) + 1
        conn.execute(
            """INSERT OR REPLACE INTO tracks
               (commontrack_id, variant_kind, isrc, artist, title, track_rating,
                explicit_level, faith, vibes, atomic_tags, lv_block, reasons,
                rating_audience, referenced_religions, first_seen, times_served)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (cid, vk, d.get("isrc"), d.get("artist"), d.get("title"), d.get("track_rating"),
             d.get("explicit_level"), json.dumps(d.get("faith") or []),
             json.dumps(d.get("vibes") or []), json.dumps(d.get("atomic_tags") or []),
             d.get("lv_block"), json.dumps(d.get("reasons") or []),
             d.get("rating_audience"), json.dumps(d.get("referenced_religions") or []),
             first_seen, served),
        )
        conn.commit()


def increment_served(conn: sqlite3.Connection, commontrack_id: int, variant_kind: Optional[str]) -> None:
    with _LOCK:
        conn.execute(
            "UPDATE tracks SET times_served=times_served+1 WHERE commontrack_id=? AND variant_kind=?",
            (commontrack_id, _vk(variant_kind)),
        )
        conn.commit()


def list_tracks(conn: sqlite3.Connection) -> list[dict]:
    # Serialized under _LOCK for the same shared-connection reason as get().
    with _LOCK:
        rows = list(conn.execute("SELECT * FROM tracks ORDER BY artist, title"))
    return [_row_to_derived(r) for r in rows]


def seed_from_file(conn: sqlite3.Connection, path) -> tuple[int, int]:
    """Seed from demo_seed.json. Returns (new, updated)."""
    data = json.loads(Path(path).read_text())
    new = upd = 0
    for d in data:
        cid = d.get("commontrack_id")
        if cid is None:
            continue
        existed = get(conn, cid, d.get("lyric_variant_kind")) is not None
        put(conn, d)
        if existed:
            upd += 1
        else:
            new += 1
    return new, upd
