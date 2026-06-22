"""
Issue #7 (Stream B) — expand Chart Configuration in Settings to offer EVERY
Apple/iTunes genre and EVERY Musixmatch country as an addable chart.

Standalone test (no pytest): run with  .venv/bin/python tests/test_chart_config.py

Two layers:
  1. Catalog layer (deterministic, no fixtures required): the COMMITTED catalogs
     in charts_loader enumerate all 51 iTunes genres + every Musixmatch country.
     This is the core #7 deliverable — Settings → Charts can list them all even
     before any per-chart track fixture exists.
  2. Endpoint layer (requires the test_data/charts fixtures, same assumption the
     existing test_phase3_endpoints chart tests make): /api/chart-config returns
     the expanded available list, an added iTunes genre persists, and it fetches
     REAL tracks (trackCount > 0). Gracefully SKIPs if the charts dir is absent
     so a fixtureless checkout never reports a false failure.

This file intentionally does NOT touch tests/test_phase3_endpoints.py (owned by
another stream). It only adds new assertions here.
"""
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "scripts"))

# Env MUST be set before importing the apps (they connect + seed at import).
_tmp = Path(tempfile.mkdtemp(prefix="lv_chartcfg_"))
os.environ["SERVER_DB_PATH"] = str(_tmp / "srv.sqlite")
os.environ["LOCAL_DB_PATH"] = str(_tmp / "lib.sqlite")
os.environ["LYRICVIBE_SEED_PATH"] = str(_tmp / "no_seed.json")   # skip demo seeding
os.environ["LYRICVIBE_CLOUD_URL"] = "http://127.0.0.1:59999"     # cloud unreachable (chart-config is local-only)
os.environ.pop("MUSIXMATCH_API_KEY", None)                        # deterministic, no live calls
os.environ["LYRICVIBE_LOG_DIR"] = str(_tmp / "logs")
# Use the real repo chart fixtures (same assumption as test_phase3_endpoints).
os.environ.pop("LYRICVIBE_CHARTS_DIR", None)

import charts_loader  # noqa: E402

passed = 0
failed = 0
skipped = 0


def report(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}" + (f" — {detail}" if detail else ""))


def skip(name, reason=""):
    global skipped
    skipped += 1
    print(f"  SKIP  {name}" + (f" — {reason}" if reason else ""))


# Apps are imported lazily so the pure-catalog tests below can run even if the
# FastAPI app import has side effects; this mirrors the phase-3 harness shape.
from fastapi.testclient import TestClient  # noqa: E402
import local_app  # noqa: E402
import local_db  # noqa: E402

LOCAL = TestClient(local_app.app)

CHARTS_DIR = charts_loader._charts_dir()
FIXTURES_PRESENT = CHARTS_DIR.exists() and any(CHARTS_DIR.iterdir())


def _reset_local_db(name):
    local_app._conn = local_db.connect(str(_tmp / f"{name}.sqlite"))
    return local_app._conn


# ── Layer 1: committed catalogs (deterministic, fixture-independent) ──────────
def test_catalog_itunes_every_genre():
    """The iTunes genre catalog enumerates all 51 Apple/iTunes genres (the
    committed fallback alone — no fixture needed — already covers every genre)."""
    # Force the fallback path by pointing at an empty dir.
    empty = _tmp / "no_apple_json"
    empty.mkdir(exist_ok=True)
    saved = os.environ.get("LYRICVIBE_CHARTS_DIR")
    os.environ["LYRICVIBE_CHARTS_DIR"] = str(empty)
    try:
        catalog = charts_loader.apple_genre_catalog()
    finally:
        if saved is None:
            os.environ.pop("LYRICVIBE_CHARTS_DIR", None)
        else:
            os.environ["LYRICVIBE_CHARTS_DIR"] = saved

    ids = {g["id"] for g in catalog}
    names = {g["name"] for g in catalog}
    report("iTunes catalog (fallback) has all 51 genres", len(catalog) == 51, f"got {len(catalog)}")
    report("every catalog entry has id+name+chart_url",
           all(g.get("id") and g.get("name") and g.get("chart_url") for g in catalog),
           str(catalog[:1]))
    # DJ-relevant + broad coverage genres are all present.
    must_have_names = {"Dance", "Electronic", "Hip-Hop/Rap", "Pop", "Rock",
                       "Country", "R&B/Soul", "Latin", "Jazz", "Classical",
                       "Alternative", "Reggae", "K-Pop" if "K-Pop" in names else "Korean"}
    report("catalog includes the expected genre spread",
           must_have_names.issubset(names), f"missing {must_have_names - names}")
    # chart_url is the public, keyless RSS topsongs feed for each genre.
    report("every chart_url is an iTunes RSS topsongs genre feed",
           all("itunes.apple.com" in g["chart_url"] and "genre=" in g["chart_url"] for g in catalog),
           str([g["chart_url"] for g in catalog[:1]]))


def test_catalog_musixmatch_every_country():
    """The Musixmatch country catalog offers a broad set of countries (every
    major music market + many more), de-duplicated and name-sorted."""
    countries = charts_loader.musixmatch_countries()
    codes = {cc for cc, _ in countries}
    report("Musixmatch catalog has a large country set (>=100)", len(countries) >= 100, f"got {len(countries)}")
    report("country codes are unique", len(codes) == len(countries), f"{len(codes)} vs {len(countries)}")
    report("country codes are 2-letter ISO alpha-2",
           all(len(cc) == 2 and cc.isalpha() and cc.isupper() for cc, _ in countries))
    must_have = {"US", "GB", "DE", "FR", "NL", "IT", "ES", "JP", "BR", "AU",
                 "CA", "MX", "IN", "KR", "CN", "SE", "NO", "AE", "ZA", "AR"}
    report("catalog includes every major music market", must_have.issubset(codes), f"missing {must_have - codes}")
    report("catalog is sorted by display name",
           [n for _, n in countries] == sorted(n for _, n in countries))


# ── Layer 2: load() shape invariants (the test_phase3 chart contract) ─────────
def test_load_shape_invariants():
    """Expanded catalog must still satisfy the load() contract relied on by
    test_phase3_endpoints.test_charts_shape: exactly 3 categories and NO
    dangling trackIds (every referenced trackId resolves to a pool track)."""
    if not FIXTURES_PRESENT:
        skip("load() shape invariants", "no test_data/charts fixtures in this checkout")
        return
    p = charts_loader.load()
    cat_ids = {c["id"] for c in p["categories"]}
    report("load() has the 3 sources", cat_ids == {"apple", "itunes", "musixmatch"}, str(cat_ids))
    all_pool = {t["id"] for pool in p["tracks"].values() for t in pool}
    refs = {tid for c in p["categories"] for ch in c["charts"] for tid in ch["trackIds"]}
    report("load() trackIds resolve (no dangling)", refs.issubset(all_pool), f"{len(refs - all_pool)} dangling")
    it = next((c for c in p["categories"] if c["id"] == "itunes"), None)
    mx = next((c for c in p["categories"] if c["id"] == "musixmatch"), None)
    report("load() iTunes section has all 51 genre charts", it and len(it["charts"]) == 51, str(it and len(it["charts"])))
    report("load() Musixmatch section has every country chart", mx and len(mx["charts"]) == len(charts_loader.musixmatch_countries()),
           f"{mx and len(mx['charts'])}")


def test_load_missing_dir_empty():
    """Missing charts dir → empty payload (never raises). Regression guard for
    the Replit/CI graceful-degradation contract."""
    saved = os.environ.get("LYRICVIBE_CHARTS_DIR")
    os.environ["LYRICVIBE_CHARTS_DIR"] = str(_tmp / "definitely_no_charts_here")
    try:
        p = charts_loader.load()
    finally:
        if saved is None:
            os.environ.pop("LYRICVIBE_CHARTS_DIR", None)
        else:
            os.environ["LYRICVIBE_CHARTS_DIR"] = saved
    report("missing dir → categories []", p.get("categories") == [], str(p.get("categories"))[:120])
    report("missing dir → no populated pools",
           all(len(v) == 0 for v in p.get("tracks", {}).values()), str(p)[:120])


# ── Layer 3: /api/chart-config endpoint (the #7 "Done when" test) ────────────
def test_chart_config_returns_expanded_available():
    """/api/chart-config returns the expanded available list: every Apple/iTunes
    genre + every Musixmatch country as an addable chart, keyed by section."""
    if not FIXTURES_PRESENT:
        skip("/api/chart-config expanded available", "no test_data/charts fixtures in this checkout")
        return
    _reset_local_db("chartcfg_available")
    r = LOCAL.get("/api/chart-config")
    report("GET /api/chart-config 200", r.status_code == 200, r.text[:200])
    j = r.json()
    available = j.get("available") or {}
    report("available is keyed by section (dict)", isinstance(available, dict), str(available)[:120])

    it = available.get("itunes") or []
    mx = available.get("musixmatch") or []
    report("available.iTunes lists all 51 genres", len(it) == 51, f"got {len(it)}")
    report("available.Musixmatch lists every country", len(mx) == len(charts_loader.musixmatch_countries()),
           f"got {len(mx)} vs {len(charts_loader.musixmatch_countries())}")
    report("every available entry has id + name",
           all(o.get("id") and o.get("name") for o in it + mx))

    it_names = {o["name"] for o in it}
    report("available.iTunes includes Dance/Pop/Rock/Hip-Hop",
           {"Dance", "Pop", "Rock", "Hip-Hop/Rap"}.issubset(it_names), str(sorted(it_names))[:160])
    mx_ids = {o["id"] for o in mx}
    report("available.Musixmatch includes US/GB/DE/JP/BR",
           {"mx_us", "mx_gb", "mx_de", "mx_jp", "mx_br"}.issubset(mx_ids), str(sorted(mx_ids))[:160])


def test_add_genre_chart_persists_and_fetches_tracks():
    """Adding an iTunes genre chart persists it (POST /api/chart-config) and it
    fetches REAL tracks: the Dance genre's trackCount > 0 in the available list
    and its chart carries real trackIds via /api/charts."""
    if not FIXTURES_PRESENT:
        skip("add genre chart persists + fetches tracks", "no test_data/charts fixtures in this checkout")
        return
    _reset_local_db("chartcfg_add")
    dance = next((o for o in LOCAL.get("/api/chart-config").json()["available"]["itunes"]
                  if o["name"] == "Dance"), None)
    report("Dance genre is addable with real tracks", dance and dance.get("trackCount", 0) > 0,
           str(dance))

    # Enable only the Dance genre chart in the iTunes section (replaces defaults).
    r = LOCAL.post("/api/chart-config", json={"sections": [{"id": "itunes", "charts": ["it_17"]}]})
    report("POST /api/chart-config (enable Dance) 200", r.status_code == 200, r.text)
    j = LOCAL.get("/api/chart-config").json()
    sec = next((s for s in j["sections"] if s["id"] == "itunes"), {})
    report("enabled iTunes chart persists as it_17", sec.get("charts") == ["it_17"], str(sec))

    # The persisted chart resolves to real tracks through /api/charts.
    payload = LOCAL.get("/api/charts").json()
    chart = next((ch for c in payload["categories"] if c["id"] == "itunes"
                  for ch in c["charts"] if ch["id"] == "it_17"), None)
    report("Dance chart carries real trackIds", chart and len(chart.get("trackIds") or []) > 0, str(chart))
    all_pool = {t["id"] for pool in payload["tracks"].values() for t in pool}
    resolves = chart and all(tid in all_pool for tid in chart["trackIds"])
    report("Dance chart trackIds all resolve to pool tracks", bool(resolves))


def test_add_country_chart_persists():
    """Adding a Musixmatch country chart (even one without a track fixture) is
    accepted and persisted — it is addable; tracks resolve once a fixture exists."""
    if not FIXTURES_PRESENT:
        skip("add country chart persists", "no test_data/charts fixtures in this checkout")
        return
    _reset_local_db("chartcfg_country")
    r = LOCAL.post("/api/chart-config", json={"sections": [{"id": "musixmatch", "charts": ["mx_gb"]}]})
    report("POST /api/chart-config (enable GB) 200", r.status_code == 200, r.text)
    sec = next((s for s in LOCAL.get("/api/chart-config").json()["sections"]
                if s["id"] == "musixmatch"), {})
    report("enabled Musixmatch chart persists as mx_gb", sec.get("charts") == ["mx_gb"], str(sec))
    # US (has a fixture) resolves real tracks; GB may be empty until a fixture lands.
    payload = LOCAL.get("/api/charts").json()
    us = next((ch for c in payload["categories"] if c["id"] == "musixmatch"
               for ch in c["charts"] if ch["id"] == "mx_us"), None)
    report("US Musixmatch chart (fixture-backed) has real tracks",
           us and len(us.get("trackIds") or []) > 0, str(us))


if __name__ == "__main__":
    print("== Issue #7 (Stream B): expanded Chart Configuration ==")
    test_catalog_itunes_every_genre()
    test_catalog_musixmatch_every_country()
    test_load_shape_invariants()
    test_load_missing_dir_empty()
    test_chart_config_returns_expanded_available()
    test_add_genre_chart_persists_and_fetches_tracks()
    test_add_country_chart_persists()
    print(f"\n== summary: {passed} passed, {failed} failed, {skipped} skipped ==")
    sys.exit(1 if failed else 0)
