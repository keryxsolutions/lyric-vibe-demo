"""
LyricVibe Playlists — T1 (schema + CRUD + membership helpers).

Standalone harness (repo convention: own report(), NO pytest). Env overrides are
set BEFORE importing the app modules so the local app connects against an
ISOLATED temp DB (never the user's real ~/.lyricvibe/library.sqlite).

Covers:
  - DB helpers: create→list→rename→delete lifecycle; delete cascades members but
    leaves library rows untouched; owned ("/tmp/x.mp3") + unowned ("drop:abc")
    members both list in position order; same file_path twice = duplicates with
    distinct positions; remove_duplicates keeps first by position (MIN) and
    returns the count removed; reorder rewrites positions 0..n; remove_member by
    (file_path, position).
  - Endpoints (in-process TestClient, mirrors tests/test_phase3_endpoints.py):
    GET empty→[]; POST→{id}; GET shows it; PUT renames; DELETE removes;
    GET /{id}/tracks lists members after add; PUT/DELETE 404 on unknown id.

Run:  .venv/bin/python tests/test_playlists.py
"""

import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "scripts"))

# ── ISOLATED temp DB BEFORE import (apps connect + seed at import time) ───────
_tmp = Path(tempfile.mkdtemp(prefix="lv_playlists_"))
os.environ["LOCAL_DB_PATH"] = str(_tmp / "lib.sqlite")
os.environ["SERVER_DB_PATH"] = str(_tmp / "srv.sqlite")
os.environ["LYRICVIBE_SEED_PATH"] = str(_tmp / "no_seed.json")  # skip demo seeding
os.environ["LYRICVIBE_CLOUD_URL"] = "http://127.0.0.1:59999"   # cloud unreachable
os.environ["LYRICVIBE_LOG_DIR"] = str(_tmp / "logs")
os.environ.pop("MUSIXMATCH_API_KEY", None)                      # deterministic, no live calls

from fastapi.testclient import TestClient  # noqa: E402

import local_app  # noqa: E402
import local_db  # noqa: E402

LOCAL = TestClient(local_app.app)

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


# Unique temp-DB filenames per scenario (each gets a fully isolated DB).
_n = [0]


def fresh_conn():
    _n[0] += 1
    return local_db.connect(str(_tmp / f"h_{_n[0]}.sqlite"))


def run(name, fn):
    """Run a scenario, converting unexpected exceptions (e.g. a missing helper
    during RED) into a single FAIL line naming the cause."""
    print(f"\n--- {name} ---")
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        report(name, False, f"{type(e).__name__}: {e}")


# ── DB helper scenarios ───────────────────────────────────────────────────────

def db_lifecycle():
    conn = fresh_conn()
    pid = local_db.create_playlist(conn, "Friday Night", icon="crate")
    report("db: create_playlist returns int id", isinstance(pid, int) and pid > 0, f"got {pid!r}")
    pls = local_db.list_playlists(conn)
    report("db: list shows 1 playlist after create", len(pls) == 1, f"got {len(pls)}")
    report("db: created playlist has name + icon",
           pls[0]["name"] == "Friday Night" and pls[0]["icon"] == "crate", str(pls[0]))
    report("db: list ordered by (position, id)", pls[0]["position"] is not None, str(pls[0]))

    ok = local_db.rename_playlist(conn, pid, "Saturday", icon="rock")
    report("db: rename returns True", ok is True, str(ok))
    row = local_db.list_playlists(conn)[0]
    report("db: rename updates name + icon",
           row["name"] == "Saturday" and row["icon"] == "rock", str(row))

    ok = local_db.rename_playlist(conn, pid, "Sunday")
    report("db: rename without icon keeps prior icon", ok is True, str(ok))
    row = local_db.list_playlists(conn)[0]
    report("db: name=Sunday, icon still rock",
           row["name"] == "Sunday" and row["icon"] == "rock", str(row))

    ok = local_db.delete_playlist(conn, pid)
    report("db: delete returns True", ok is True, str(ok))
    report("db: list empty after delete", local_db.list_playlists(conn) == [], "not empty")
    report("db: delete again returns False", local_db.delete_playlist(conn, pid) is False, "not False")


def db_cascade_preserves_library():
    conn = fresh_conn()
    pid = local_db.create_playlist(conn, "P")
    fp = "/tmp/real_track.mp3"
    local_db.upsert(conn, fp, {"artist": "A", "title": "T"}, lv_written=False)
    report("db: library row inserted", local_db.get(conn, fp) is not None, "missing")
    local_db.add_member(conn, pid, fp)
    report("db: member added", len(local_db.list_members(conn, pid)) == 1, "not added")

    ok = local_db.delete_playlist(conn, pid)
    report("db: delete returns True", ok is True, str(ok))
    report("db: members cascaded to empty", local_db.list_members(conn, pid) == [], "not empty")
    # THE invariant: the real library row is UNCHANGED.
    report("db: library row STILL exists after cascade", local_db.get(conn, fp) is not None, "deleted!")


def db_owned_and_unowned():
    conn = fresh_conn()
    pid = local_db.create_playlist(conn, "P")
    local_db.add_member(conn, pid, "/tmp/x.mp3")   # owned (real path)
    local_db.add_member(conn, pid, "drop:abc")     # unowned (synthetic)
    members = local_db.list_members(conn, pid)
    report("db: both owned + unowned members present", len(members) == 2, f"got {len(members)}")
    report("db: members in position order",
           [m["file_path"] for m in members] == ["/tmp/x.mp3", "drop:abc"],
           str([m["file_path"] for m in members]))
    report("db: positions ascending 0,1",
           [m["position"] for m in members] == [0, 1],
           str([m["position"] for m in members]))


def db_duplicates_allowed():
    conn = fresh_conn()
    pid = local_db.create_playlist(conn, "P")
    local_db.add_member(conn, pid, "/tmp/dup.mp3")
    local_db.add_member(conn, pid, "/tmp/dup.mp3")  # duplicate allowed
    members = local_db.list_members(conn, pid)
    report("db: same file_path twice → 2 rows", len(members) == 2, f"got {len(members)}")
    report("db: duplicate members have distinct positions",
           members[0]["position"] != members[1]["position"],
           str([m["position"] for m in members]))


def db_remove_duplicates():
    conn = fresh_conn()
    pid = local_db.create_playlist(conn, "P")
    local_db.add_member(conn, pid, "/tmp/a.mp3")  # pos 0 (kept)
    local_db.add_member(conn, pid, "/tmp/a.mp3")  # pos 1 (dup)
    local_db.add_member(conn, pid, "/tmp/b.mp3")  # pos 2
    local_db.add_member(conn, pid, "/tmp/a.mp3")  # pos 3 (dup)
    removed = local_db.remove_duplicates(conn, pid)
    report("db: remove_duplicates returns count removed (2)", removed == 2, f"got {removed}")
    members = local_db.list_members(conn, pid)
    report("db: 2 members remain (a@first + b)", len(members) == 2, f"got {len(members)}")
    a = [m for m in members if m["file_path"] == "/tmp/a.mp3"]
    report("db: a.mp3 kept exactly once at MIN position 0",
           len(a) == 1 and a[0]["position"] == 0, str(a))
    # no-dup playlist: returns 0, changes nothing
    removed2 = local_db.remove_duplicates(conn, pid)
    report("db: no-dup remove_duplicates returns 0", removed2 == 0, f"got {removed2}")
    report("db: no-dup playlist unchanged", len(local_db.list_members(conn, pid)) == 2, "changed")


def db_reorder():
    conn = fresh_conn()
    pid = local_db.create_playlist(conn, "P")
    local_db.add_member(conn, pid, "/tmp/a.mp3")  # pos 0
    local_db.add_member(conn, pid, "/tmp/b.mp3")  # pos 1
    local_db.add_member(conn, pid, "/tmp/c.mp3")  # pos 2
    # Desired order: c, a, b → positions rewritten 0,1,2.
    local_db.reorder_members(conn, pid, ["/tmp/c.mp3", "/tmp/a.mp3", "/tmp/b.mp3"])
    members = local_db.list_members(conn, pid)
    report("db: reorder reflects new order",
           [m["file_path"] for m in members] == ["/tmp/c.mp3", "/tmp/a.mp3", "/tmp/b.mp3"],
           str([m["file_path"] for m in members]))
    report("db: positions rewritten 0..n",
           [m["position"] for m in members] == [0, 1, 2],
           str([m["position"] for m in members]))


def db_remove_member():
    conn = fresh_conn()
    pid = local_db.create_playlist(conn, "P")
    local_db.add_member(conn, pid, "/tmp/a.mp3")  # pos 0
    local_db.add_member(conn, pid, "/tmp/a.mp3")  # pos 1 (dup)
    ok = local_db.remove_member(conn, pid, "/tmp/a.mp3", 0)
    report("db: remove_member (path,pos) returns True", ok is True, str(ok))
    members = local_db.list_members(conn, pid)
    report("db: only the dup at pos 1 remains",
           len(members) == 1 and members[0]["position"] == 1, str(members))
    report("db: remove_member unknown position returns False",
           local_db.remove_member(conn, pid, "/tmp/a.mp3", 99) is False, "not False")


# ── Endpoint contract scenarios (in-process TestClient) ───────────────────────

def endpoints_contract():
    # Point the app's module connection at a fresh isolated DB.
    local_app._conn = local_db.connect(str(_tmp / "endpoints.sqlite"))

    r = LOCAL.get("/api/playlists")
    report("ep: GET /api/playlists 200", r.status_code == 200, f"status={r.status_code}")
    report("ep: empty list is []", r.json().get("playlists") == [], str(r.json()))

    r = LOCAL.post("/api/playlists", json={"name": "Mix1", "icon": "crate"})
    report("ep: POST returns 200", r.status_code == 200, f"status={r.status_code}")
    pid = r.json().get("id")
    report("ep: POST returns {id} int", isinstance(pid, int) and pid > 0, str(r.json()))

    r = LOCAL.get("/api/playlists")
    rows = r.json().get("playlists", [])
    report("ep: GET shows created playlist",
           any(p["id"] == pid and p["name"] == "Mix1" and p["icon"] == "crate" for p in rows), str(rows))

    r = LOCAL.put(f"/api/playlists/{pid}", json={"name": "Mix2"})
    report("ep: PUT rename 200", r.status_code == 200, f"status={r.status_code}")
    r = LOCAL.get("/api/playlists")
    rows = r.json().get("playlists", [])
    report("ep: PUT changed name", any(p["id"] == pid and p["name"] == "Mix2" for p in rows), str(rows))

    r = LOCAL.delete(f"/api/playlists/{pid}")
    report("ep: DELETE 200", r.status_code == 200, f"status={r.status_code}")
    r = LOCAL.get("/api/playlists")
    rows = r.json().get("playlists", [])
    report("ep: DELETE removed it", not any(p["id"] == pid for p in rows), str(rows))

    # GET /{id}/tracks lists members after add. T1 has no add-member endpoint, so
    # seed members directly via the helper on the app's connection.
    pid2 = LOCAL.post("/api/playlists", json={"name": "WithTracks"}).json()["id"]
    local_db.add_member(local_app._conn, pid2, "/tmp/t.mp3")
    local_db.add_member(local_app._conn, pid2, "drop:u")
    r = LOCAL.get(f"/api/playlists/{pid2}/tracks")
    report("ep: GET /{id}/tracks 200", r.status_code == 200, f"status={r.status_code}")
    tracks = r.json().get("tracks", [])
    report("ep: tracks lists both members in order",
           [t["file_path"] for t in tracks] == ["/tmp/t.mp3", "drop:u"], str(tracks))

    # 404s on unknown ids.
    report("ep: PUT unknown id → 404",
           LOCAL.put("/api/playlists/999999", json={"name": "X"}).status_code == 404, "not 404")
    report("ep: DELETE unknown id → 404",
           LOCAL.delete("/api/playlists/999999").status_code == 404, "not 404")


def endpoints_add_member():
    # T4: POST /api/playlists/{id}/members {file_path} appends a member.
    # Duplicates are allowed by design (the member PK includes position), so the
    # same file_path posted twice yields TWO members. Unknown playlist id → 404.
    local_app._conn = local_db.connect(str(_tmp / "members.sqlite"))

    pid = LOCAL.post("/api/playlists", json={"name": "Crate"}).json()["id"]

    # Add an owned real-path member via the new endpoint.
    r = LOCAL.post(f"/api/playlists/{pid}/members", json={"file_path": "/tmp/owned.mp3"})
    report("ep: POST /members 200", r.status_code == 200, f"status={r.status_code} {r.text}")
    report("ep: POST /members returns {ok:true}", (r.json() or {}).get("ok") is True, str(r.json()))
    tr = LOCAL.get(f"/api/playlists/{pid}/tracks").json().get("tracks", [])
    report("ep: GET /tracks lists the added member",
           [t["file_path"] for t in tr] == ["/tmp/owned.mp3"], str(tr))

    # An unowned synthetic (drop:) member also adds — drag-to-playlist works for
    # ALL track types (owned + catalog/chart/unowned), keyed on file_path.
    LOCAL.post(f"/api/playlists/{pid}/members", json={"file_path": "drop:chartrow"})
    tr = LOCAL.get(f"/api/playlists/{pid}/tracks").json().get("tracks", [])
    report("ep: unowned drop: member also lists (all track types)",
           [t["file_path"] for t in tr] == ["/tmp/owned.mp3", "drop:chartrow"], str(tr))

    # Duplicates allowed: posting the SAME file_path again yields TWO members
    # at distinct positions.
    LOCAL.post(f"/api/playlists/{pid}/members", json={"file_path": "/tmp/owned.mp3"})
    tr = LOCAL.get(f"/api/playlists/{pid}/tracks").json().get("tracks", [])
    owned = [t for t in tr if t["file_path"] == "/tmp/owned.mp3"]
    report("ep: duplicate file_path → 2 owned members (duplicates allowed)",
           len(owned) == 2, f"got {len(owned)} owned: {tr}")
    report("ep: duplicate members have distinct positions",
           owned[0]["position"] != owned[1]["position"], str([t["position"] for t in owned]))

    # Unknown playlist id → 404 (mirrors the PUT/DELETE unknown-id behavior).
    r404 = LOCAL.post("/api/playlists/999999/members", json={"file_path": "/tmp/x.mp3"})
    report("ep: POST /members unknown id → 404", r404.status_code == 404, f"status={r404.status_code}")


def endpoints_reorder():
    # T5: PUT /api/playlists/{id}/order {order:[file_paths]} rewrites member
    # positions (chart-position pattern: stored position shown as #; drag-reorder
    # rewrites positions; sorts are a non-destructive view). Duplicate-safe — a
    # playlist may contain the same track more than once, so reordering by a
    # file_path list must still yield distinct 0..n-1 positions. Unknown id → 404.
    local_app._conn = local_db.connect(str(_tmp / "reorder.sqlite"))

    pid = LOCAL.post("/api/playlists", json={"name": "Set"}).json()["id"]
    for fp in ["/tmp/a.mp3", "/tmp/b.mp3", "/tmp/c.mp3"]:
        LOCAL.post(f"/api/playlists/{pid}/members", json={"file_path": fp})
    # Members A,B,C at positions 0,1,2.

    r = LOCAL.put(f"/api/playlists/{pid}/order",
                  json={"order": ["/tmp/b.mp3", "/tmp/a.mp3", "/tmp/c.mp3"]})
    report("ep: PUT /order 200", r.status_code == 200, f"status={r.status_code} {r.text}")
    report("ep: PUT /order returns {ok:true}", (r.json() or {}).get("ok") is True, str(r.json()))
    tr = LOCAL.get(f"/api/playlists/{pid}/tracks").json().get("tracks", [])
    report("ep: reorder reflects new order B,A,C",
           [t["file_path"] for t in tr] == ["/tmp/b.mp3", "/tmp/a.mp3", "/tmp/c.mp3"], str(tr))
    report("ep: positions rewritten 0,1,2 distinct",
           [t["position"] for t in tr] == [0, 1, 2], str([t["position"] for t in tr]))

    # Duplicate-safe: the playlist holds A twice. Reordering by a file_path list
    # that names A twice must still produce distinct 0..n-1 positions (reorder_members
    # consumes one parked slot per occurrence in ascending order).
    pid2 = LOCAL.post("/api/playlists", json={"name": "Dups"}).json()["id"]
    for fp in ["/tmp/a.mp3", "/tmp/b.mp3", "/tmp/a.mp3"]:  # A,B,A
        LOCAL.post(f"/api/playlists/{pid2}/members", json={"file_path": fp})
    r2 = LOCAL.put(f"/api/playlists/{pid2}/order",
                   json={"order": ["/tmp/b.mp3", "/tmp/a.mp3", "/tmp/a.mp3"]})
    report("ep: duplicate reorder PUT 200", r2.status_code == 200, f"status={r2.status_code} {r2.text}")
    tr2 = LOCAL.get(f"/api/playlists/{pid2}/tracks").json().get("tracks", [])
    report("ep: duplicate reorder -> 3 distinct positions 0,1,2",
           len(tr2) == 3 and [t["position"] for t in tr2] == [0, 1, 2], str(tr2))
    report("ep: duplicate reorder reflects B,A,A order",
           [t["file_path"] for t in tr2] == ["/tmp/b.mp3", "/tmp/a.mp3", "/tmp/a.mp3"], str(tr2))

    # Unknown playlist id → 404 (mirrors PUT/DELETE /members unknown-id behavior).
    r404 = LOCAL.put("/api/playlists/999999/order", json={"order": ["/tmp/x.mp3"]})
    report("ep: PUT /order unknown id → 404", r404.status_code == 404, f"status={r404.status_code}")

    # Bad payload is rejected (4xx — a non-list is rejected by the type layer as
    # 422, mirroring AddMemberRequest; a list containing a non-string is rejected
    # by the handler as 400). Either way it must NOT be accepted.
    rbad = LOCAL.put(f"/api/playlists/{pid}/order", json={"order": "notalist"})
    report("ep: PUT /order non-list order rejected (4xx)",
           rbad.status_code in (400, 422), f"status={rbad.status_code}")
    rbad2 = LOCAL.put(f"/api/playlists/{pid}/order", json={"order": ["ok", 123]})
    report("ep: PUT /order list with non-string element → 400",
           rbad2.status_code == 400, f"status={rbad2.status_code}")


def sidebar_order_playlists_kind():
    # T5: `playlists` is now a VALID sidebar-order kind (was 400 — only
    # vibes/charts were accepted). It round-trips an order through
    # GET/POST /api/sidebar-order?kind=playlists so the sidebar can persist a
    # manual playlist order.
    local_app._conn = local_db.connect(str(_tmp / "sidebar_pl.sqlite"))

    r = LOCAL.get("/api/sidebar-order?kind=playlists")
    report("ep: GET sidebar-order kind=playlists 200 (no longer 400)",
           r.status_code == 200, f"status={r.status_code}")
    report("ep: GET returns kind=playlists + an order list",
           (r.json() or {}).get("kind") == "playlists"
           and isinstance((r.json() or {}).get("order"), list), str(r.json()))

    r2 = LOCAL.post("/api/sidebar-order", json={"kind": "playlists", "order": ["3", "1", "2"]})
    report("ep: POST sidebar-order kind=playlists 200", r2.status_code == 200, f"status={r2.status_code}")
    r3 = LOCAL.get("/api/sidebar-order?kind=playlists")
    report("ep: sidebar-order playlists round-trips the order",
           (r3.json() or {}).get("order") == ["3", "1", "2"], str(r3.json()))


# ── T7 Export scenarios ───────────────────────────────────────────────────────
# m3u8 export: OWNED members only (real file_path; NOT drop:/chart: synthetic).
# The backend returns {entries, owned, unowned, total}; entries are
# {artist,title,path} with path = the absolute file_path. The UI renders the
# .m3u8 TEXT from entries via a pure client-side fn (buildM3u8) — node-tested
# in tests/test_ui_m3u8_export.js — so the BOM/#EXTINF format assertions live
# there. Here we lock the BACKEND contract: owned-only filtering, real absolute
# paths, ZERO drop:/chart: paths, correct counts, 404 on unknown playlist.
def endpoints_export_m3u8():
    local_app._conn = local_db.connect(str(_tmp / "export_m3u8.sqlite"))
    srcd = Path(tempfile.mkdtemp(prefix="lv_exp_src_"))
    f1 = srcd / "owned_one.mp3"; f1.write_bytes(b"AUDIO_ONE")
    f2 = srcd / "owned_two.mp3"; f2.write_bytes(b"AUDIO_TWO")
    pid = LOCAL.post("/api/playlists", json={"name": "ExportMix"}).json()["id"]
    # Two OWNED members (real temp files, each with a library row).
    local_db.upsert(local_app._conn, str(f1), {"artist": "Alpha", "title": "One", "isrc": "ISRC1", "vibes": ["Wedding"]}, lv_written=False)
    local_db.upsert(local_app._conn, str(f2), {"artist": "Bravo", "title": "Two", "vibes": ["Party"]}, lv_written=False)
    local_db.add_member(local_app._conn, pid, str(f1))
    local_db.add_member(local_app._conn, pid, str(f2))
    # Two UNOWNED members (drop:/chart: synthetic rows — resolve to a library
    # row via the membership key, but have NO real file → excluded from m3u8).
    local_db.upsert(local_app._conn, "drop:ct123:original", {"artist": "Charlie", "title": "Three", "isrc": "ISRC3", "vibes": ["Ceremony"]}, lv_written=False)
    local_db.upsert(local_app._conn, "chart:beatport:42", {"artist": "Delta", "title": "Four", "isrc": "ISRC4", "vibes": ["Club"]}, lv_written=False)
    local_db.add_member(local_app._conn, pid, "drop:ct123:original")
    local_db.add_member(local_app._conn, pid, "chart:beatport:42")

    r = LOCAL.get(f"/api/playlists/{pid}/export?format=m3u8")
    report("ep: GET export m3u8 200", r.status_code == 200, f"status={r.status_code} {r.text}")
    j = r.json() or {}
    report("ep: m3u8 counts owned=2 / unowned=2 / total=4",
           j.get("owned") == 2 and j.get("unowned") == 2 and j.get("total") == 4, str(j))
    entries = j.get("entries", [])
    report("ep: m3u8 entries are owned-only (exactly 2)", len(entries) == 2, f"got {len(entries)}: {entries}")
    paths = [e.get("path") for e in entries]
    report("ep: m3u8 entry paths are the real absolute temp paths",
           str(f1) in paths and str(f2) in paths, str(paths))
    report("ep: m3u8 entries carry artist/title from the library row",
           any(e.get("artist") == "Alpha" and e.get("title") == "One" for e in entries), str(entries))
    report("ep: ZERO unowned/drop:/chart: paths in entries",
           not any(("drop:" in str(p)) or ("chart:" in str(p)) for p in paths), str(paths))
    # Default format (no ?format=) is m3u8.
    rdef = LOCAL.get(f"/api/playlists/{pid}/export")
    report("ep: default export format is m3u8",
           rdef.status_code == 200 and "entries" in (rdef.json() or {}), str(rdef.status_code))
    # Unknown format → 400.
    report("ep: export unknown format → 400",
           LOCAL.get(f"/api/playlists/{pid}/export?format=nope").status_code == 400, "not 400")
    # Unknown playlist → 404 (mirrors PUT/DELETE/members).
    report("ep: export m3u8 unknown id → 404",
           LOCAL.get("/api/playlists/999999/export?format=m3u8").status_code == 404, "not 404")


# to-source export: the DJ's acquisition shopping list — UNOWNED members only
# (artist/title/isrc/vibes). Owned members are EXCLUDED (they're already on disk).
# Returned as CSV text in `content` (UTF-8 no BOM).
def endpoints_export_tosource():
    local_app._conn = local_db.connect(str(_tmp / "export_tosource.sqlite"))
    pid = LOCAL.post("/api/playlists", json={"name": "SourceMix"}).json()["id"]
    # Owned (must be EXCLUDED from the to-source list).
    local_db.upsert(local_app._conn, "/tmp/owned.mp3", {"artist": "Alpha", "title": "Own", "isrc": "OWNISRC", "vibes": ["Party"]}, lv_written=False)
    local_db.add_member(local_app._conn, pid, "/tmp/owned.mp3")
    # Unowned (must be INCLUDED).
    local_db.upsert(local_app._conn, "drop:ct9:original", {"artist": "Charlie", "title": "Need", "isrc": "NEEDISRC", "vibes": ["Wedding", "Ceremony"]}, lv_written=False)
    local_db.add_member(local_app._conn, pid, "drop:ct9:original")
    local_db.upsert(local_app._conn, "chart:bp:7", {"artist": "Delta", "title": "Seek", "isrc": "SEEKISRC", "vibes": []}, lv_written=False)
    local_db.add_member(local_app._conn, pid, "chart:bp:7")

    r = LOCAL.get(f"/api/playlists/{pid}/export?format=tosource")
    report("ep: GET export tosource 200", r.status_code == 200, f"status={r.status_code} {r.text}")
    j = r.json() or {}
    content = j.get("content", "")
    report("ep: tosource counts owned=1 / unowned=2 / total=3",
           j.get("owned") == 1 and j.get("unowned") == 2 and j.get("total") == 3, str(j))
    report("ep: tosource CSV has a header row", content.startswith("artist,title,isrc,vibes"), repr(content[:40]))
    report("ep: tosource includes unowned Charlie + NEEDISRC",
           "Charlie" in content and "NEEDISRC" in content, content)
    report("ep: tosource includes unowned Delta + SEEKISRC",
           "Delta" in content and "SEEKISRC" in content, content)
    report("ep: tosource EXCLUDES owned Alpha + OWNISRC",
           "Alpha" not in content and "OWNISRC" not in content, content)
    report("ep: tosource has ZERO drop:/chart: synthetic keys",
           "drop:" not in content and "chart:" not in content, content)
    report("ep: tosource unknown id → 404",
           LOCAL.get("/api/playlists/999999/export?format=tosource").status_code == 404, "not 404")


# Export files: copies each OWNED member's real file into dest_dir UNCHANGED
# (shutil.copy2; same filename, unrenamed). Unowned + missing files are SKIPPED —
# one missing file never errors the batch. Originals are never modified.
def endpoints_export_files():
    local_app._conn = local_db.connect(str(_tmp / "export_files.sqlite"))
    srcd = Path(tempfile.mkdtemp(prefix="lv_expf_src_"))
    destd = Path(tempfile.mkdtemp(prefix="lv_expf_dest_"))
    f1 = srcd / "owned_one.mp3"; f1.write_bytes(b"AUDIO_ONE")
    f2 = srcd / "owned_two.mp3"; f2.write_bytes(b"AUDIO_TWO")
    pid = LOCAL.post("/api/playlists", json={"name": "CopyMix"}).json()["id"]
    for fp, art in [(str(f1), "Alpha"), (str(f2), "Bravo")]:
        local_db.upsert(local_app._conn, fp, {"artist": art, "title": "T"}, lv_written=False)
        local_db.add_member(local_app._conn, pid, fp)
    # Unowned (no file → skipped).
    local_db.upsert(local_app._conn, "drop:ct1:original", {"artist": "C", "title": "T"}, lv_written=False)
    local_db.add_member(local_app._conn, pid, "drop:ct1:original")
    # Owned-but-MISSING (real path shape, but the file does not exist → skipped;
    # never errors the whole batch).
    ghost = str(srcd / "ghost.mp3")
    local_db.upsert(local_app._conn, ghost, {"artist": "G", "title": "T"}, lv_written=False)
    local_db.add_member(local_app._conn, pid, ghost)

    r = LOCAL.post(f"/api/playlists/{pid}/export-files", json={"dest_dir": str(destd)})
    report("ep: POST export-files 200", r.status_code == 200, f"status={r.status_code} {r.text}")
    j = r.json() or {}
    report("ep: export-files copied=2 (owned, present)", j.get("copied") == 2, str(j))
    report("ep: export-files skipped=2 (unowned + missing)", j.get("skipped") == 2, str(j))
    report("ep: dest has owned_one.mp3", (destd / "owned_one.mp3").is_file(), "missing copy")
    report("ep: dest has owned_two.mp3", (destd / "owned_two.mp3").is_file(), "missing copy")
    report("ep: copies match original bytes (unchanged content)",
           (destd / "owned_one.mp3").read_bytes() == b"AUDIO_ONE", "content mismatch")
    report("ep: originals untouched (still present, same bytes)",
           f1.is_file() and f1.read_bytes() == b"AUDIO_ONE", "originals modified")
    report("ep: ghost.mp3 NOT copied (missing skipped, batch survived)",
           not (destd / "ghost.mp3").is_file(), "ghost copied!")
    report("ep: export-files unknown id → 404",
           LOCAL.post("/api/playlists/999999/export-files", json={"dest_dir": str(destd)}).status_code == 404, "not 404")
    report("ep: export-files missing dest_dir → 400",
           LOCAL.post(f"/api/playlists/{pid}/export-files", json={}).status_code in (400, 422), "not 4xx")


# T8 Remove duplicates: POST /api/playlists/{id}/remove-duplicates deletes
# duplicate members within a playlist, keeping the FIRST occurrence of each
# file_path by position (MIN) — mirrors Traktor. Returns {removed: <count>}.
# A dup-free playlist returns removed=0 and changes nothing. Unknown id → 404
# (mirrors PUT/DELETE/export).
def endpoints_remove_duplicates():
    local_app._conn = local_db.connect(str(_tmp / "dedupe.sqlite"))

    pid = LOCAL.post("/api/playlists", json={"name": "Dups"}).json()["id"]
    # The same file_path 3x (positions 0,1,2) + a unique one (position 3).
    for _ in range(3):
        LOCAL.post(f"/api/playlists/{pid}/members", json={"file_path": "/tmp/a.mp3"})
    LOCAL.post(f"/api/playlists/{pid}/members", json={"file_path": "/tmp/b.mp3"})

    r = LOCAL.post(f"/api/playlists/{pid}/remove-duplicates")
    report("ep: POST remove-duplicates 200", r.status_code == 200, f"status={r.status_code} {r.text}")
    j = r.json() or {}
    report("ep: remove-duplicates returns {removed:2}", j.get("removed") == 2, str(j))
    tr = LOCAL.get(f"/api/playlists/{pid}/tracks").json().get("tracks", [])
    report("ep: 2 members remain (first A + B)", len(tr) == 2, f"got {len(tr)}: {tr}")
    report("ep: remaining members keep first occurrence by position (A@0, B@3)",
           [t["file_path"] for t in tr] == ["/tmp/a.mp3", "/tmp/b.mp3"]
           and [t["position"] for t in tr] == [0, 3],
           str([(t["file_path"], t["position"]) for t in tr]))

    # A now-dup-free playlist: removed==0 and members unchanged.
    r2 = LOCAL.post(f"/api/playlists/{pid}/remove-duplicates")
    report("ep: dup-free remove-duplicates returns {removed:0}",
           (r2.json() or {}).get("removed") == 0, str(r2.json()))
    tr2 = LOCAL.get(f"/api/playlists/{pid}/tracks").json().get("tracks", [])
    report("ep: dup-free playlist members unchanged",
           [t["file_path"] for t in tr2] == ["/tmp/a.mp3", "/tmp/b.mp3"], str(tr2))

    # Unknown playlist id → 404 (mirrors PUT/DELETE/export/members).
    r404 = LOCAL.post("/api/playlists/999999/remove-duplicates")
    report("ep: remove-duplicates unknown id → 404", r404.status_code == 404, f"status={r404.status_code}")


if __name__ == "__main__":
    print("LyricVibe Playlists — T1 (schema + CRUD + members)\n")
    run("DB CRUD lifecycle", db_lifecycle)
    run("DB cascade preserves library row", db_cascade_preserves_library)
    run("DB owned + unowned members", db_owned_and_unowned)
    run("DB duplicates allowed", db_duplicates_allowed)
    run("DB remove_duplicates", db_remove_duplicates)
    run("DB reorder_members", db_reorder)
    run("DB remove_member", db_remove_member)
    run("Endpoint contracts", endpoints_contract)
    run("Endpoint add-member (T4)", endpoints_add_member)
    run("Endpoint reorder (T5)", endpoints_reorder)
    run("Sidebar-order playlists kind (T5)", sidebar_order_playlists_kind)
    run("Endpoint export m3u8 (T7)", endpoints_export_m3u8)
    run("Endpoint export to-source (T7)", endpoints_export_tosource)
    run("Endpoint export-files (T7)", endpoints_export_files)
    run("Endpoint remove-duplicates (T8)", endpoints_remove_duplicates)

    print(f"\n{'=' * 50}")
    print(f"Results: {passed} passed, {failed} failed, {passed + failed} total")
    if failed:
        print("STATUS: FAILURES DETECTED")
        sys.exit(1)
    print("STATUS: ALL TESTS PASSED")
    sys.exit(0)
