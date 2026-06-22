"""
LyricVibe Vibe Classifier — regression tests (spec §6).

Locks the behavior of ``src/classifier.py``: the explicitness decision table
(§6.3), faith derivation (§6.4), and the ten positive-polarity default vibes
(§6.5).

Two layers:
  1. **Synthetic logic tests** — self-contained (no fixtures/audio/key needed):
     build analysis payloads in-test and assert the decision table, faith rules,
     and Option A exclusion. These always run.
  2. **Fixture-integration tests** — classify the real ``test_data/musixmatch/``
     fixtures and assert the hand-verified outputs. Skipped if the gitignored
     fixtures are absent (CI / fresh clone).

Mirrors the repo's custom ``report()`` test style (no pytest).

Run:  .venv/bin/python tests/test_classifier.py
"""

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from classifier import (  # noqa: E402
    DEFAULT_VIBES,
    Classification,
    classify,
)

passed = 0
failed = 0

FIX_DIR = REPO / "test_data" / "musixmatch"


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


# ── Synthetic analysis-payload builder ───────────────────────────────────────

_ALL_CATS = [
    "sexual", "violence", "hate", "harassment", "illicit", "self-harm",
    "sexual/minors", "violence/graphic", "hate/threatening",
    "harassment/threatening", "illicit/violent", "self-harm/intent",
    "self-harm/instructions",
]


def analysis(
    audience=None,
    severities=None,
    present_cats=None,
    needs_mod=False,
    moods=None,
    themes=None,
    has_refs=None,
    referenced_religions=None,
    has_rating=True,
    has_moderation=True,
):
    """Build a minimal analysis payload matching the fetch_musixmatch shape."""
    a: dict = {}
    if has_rating:
        a["rating"] = {"audience": audience}
    if has_moderation:
        present = set(present_cats or [])
        a["moderation"] = {
            "needs_moderation": needs_mod,
            "categories": [
                {"category": c, "score": 0.9 if c in present else 0.0,
                 "is_present": c in present}
                for c in _ALL_CATS
            ],
        }
    if severities is not None:
        a["explicitness"] = {"explicit_expressions": [{"severity": s} for s in severities]}
    if moods is not None or themes is not None:
        a["moods"] = {"main_moods": moods or []}
        a["themes"] = {"main_themes": [{"theme": t} for t in (themes or [])]}
    if has_refs is not None:
        rel = {"has_references": has_refs}
        if referenced_religions is not None:
            rel["referenced_religions"] = referenced_religions
        a["religion"] = rel
    return a


def matched_labels(c: Classification) -> set[str]:
    return {v["label"] for v in c.vibes if v["matched"]}


# ── §6.3 Explicitness decision table ─────────────────────────────────────────

def test_explicitness_table():
    print("\n=== §6.3 Explicitness decision table ===")

    # rule 0: no analysis → Not Analyzed
    c = classify(None)
    report("EX-0: no analysis → Not Analyzed", c.explicit_level == "Not Analyzed", c.explicit_level)

    # rule 1: partial (rating missing) and nothing forcing → Uncertain
    c = classify(analysis(audience=None, has_rating=False, has_refs=False))
    report("EX-1: partial (no rating) → Uncertain", c.explicit_level == "Uncertain", c.explicit_level)

    # rule 2: critical moderation (sexual/minors) → Explicit even on partial
    c = classify(analysis(present_cats=["sexual/minors"], has_rating=False, has_refs=False))
    report("EX-2: critical moderation → Explicit", c.explicit_level == "Explicit", c.explicit_level)

    # rule 3: R → Explicit
    c = classify(analysis(audience="R", has_refs=False))
    report("EX-3: R rating → Explicit", c.explicit_level == "Explicit", c.explicit_level)

    # rule 4: strong severity → Explicit (extreme folds into strong)
    c = classify(analysis(audience="PG", severities=["extreme"], has_refs=False))
    report("EX-4: extreme severity → Explicit (folded)", c.explicit_level == "Explicit", c.explicit_level)

    # rule 5: ≥2 adult categories → Explicit
    c = classify(analysis(audience="PG", present_cats=["sexual", "violence"], has_refs=False))
    report("EX-5: 2 adult categories → Explicit", c.explicit_level == "Explicit", c.explicit_level)

    # rule 7: moderate severity → Moderate
    c = classify(analysis(audience="PG", severities=["moderate"], has_refs=False))
    report("EX-7: moderate severity → Moderate", c.explicit_level == "Moderate", c.explicit_level)

    # rule 8: PG-13 → Moderate
    c = classify(analysis(audience="PG-13", has_refs=False))
    report("EX-8: PG-13 → Moderate", c.explicit_level == "Moderate", c.explicit_level)

    # rule 9: exactly 1 adult category → Moderate
    c = classify(analysis(audience="PG", present_cats=["violence"], has_refs=False))
    report("EX-9: 1 adult category → Moderate", c.explicit_level == "Moderate", c.explicit_level)

    # rule 11: single mild expression → Mild
    c = classify(analysis(audience="PG", severities=["mild"], has_refs=False))
    report("EX-11: single mild → Mild", c.explicit_level == "Mild", c.explicit_level)

    # rule 10: two mild expressions → Moderate
    c = classify(analysis(audience="PG", severities=["mild", "mild"], has_refs=False))
    report("EX-10: two mild → Moderate", c.explicit_level == "Moderate", c.explicit_level)

    # rule 12: G, no hits → Clean
    c = classify(analysis(audience="G", has_refs=False, moods=["joy"]))
    report("EX-12: G no hits → Clean", c.explicit_level == "Clean", c.explicit_level)

    # rule 6: unknown severity + expressions → Uncertain
    c = classify(analysis(audience="PG", severities=["bogus"], has_refs=False))
    report("EX-6: unknown severity → Uncertain", c.explicit_level == "Uncertain", c.explicit_level)

    # reason-is-free-text: profanity_flag fires on ANY expression, not reason match
    c = classify(analysis(audience="PG", severities=["mild"], has_refs=False))
    report("EX-reason: profanity_flag on expression presence (not reason)",
           "profanity_flag" in c.atomic_tags, c.atomic_tags)


# ── §6.4 Faith derivation ────────────────────────────────────────────────────

def test_faith():
    print("\n=== §6.4 Faith derivation ===")

    c = classify(analysis(audience="G", has_refs=False))
    report("FAITH-1: has_references=false → Faith Neutral",
           c.faith == ["Faith Neutral"], c.faith)

    c = classify(analysis(audience="G", has_refs=True, referenced_religions=["christianity"]))
    report("FAITH-2: has_references=true + religions → Specific Faith + Faith Review",
           c.faith == ["Specific Faith", "Faith Review"], c.faith)

    # Spiritual collapse: references=true but empty religions still → Specific Faith
    c = classify(analysis(audience="G", has_refs=True, referenced_religions=[]))
    report("FAITH-3: references=true + empty religions → Specific Faith (Spiritual collapses)",
           c.faith == ["Specific Faith", "Faith Review"], c.faith)

    # religion dimension missing → Faith Review (cannot assert neutral)
    c = classify(analysis(audience="G"))  # no religion key
    report("FAITH-4: religion dimension missing → Faith Review",
           c.faith == ["Faith Review"], c.faith)


# ── §6.5 Default vibes + Option A exclusion ──────────────────────────────────

def test_vibes():
    print("\n=== §6.5 Default vibes (Option A) ===")

    # Clean, no risk, faith-neutral → the full clean-event ladder fires.
    c = classify(analysis(audience="G", has_refs=False, moods=["reflection"]))
    m = matched_labels(c)
    report("VIBE-1: clean safe track → all six clean-event vibes",
           {"Ultraclean", "Kids Event", "Radio", "Corporate", "Wedding", "Faith Neutral"} <= m, m)

    # Explicit → positive polarity means NO clean-event vibe fires.
    c = classify(analysis(audience="R", has_refs=False))
    m = matched_labels(c)
    report("VIBE-2: explicit → no clean-event vibes",
           {"Ultraclean", "Kids Event", "Radio", "Corporate", "Wedding", "Faith Neutral"}.isdisjoint(m), m)

    # Heartbreak: sad mood
    c = classify(analysis(audience="G", has_refs=False, moods=["heartbreak", "despair"]))
    report("VIBE-3: sad mood → Heartbreak", "Heartbreak" in matched_labels(c), matched_labels(c))

    # Option A crux — Flowers pattern: empowerment + heartbreak → NOT Uplifting
    c = classify(analysis(audience="PG", has_refs=False,
                          moods=["empowerment", "freedom", "heartbreak", "reflection"]))
    m = matched_labels(c)
    report("VIBE-4 (Option A): empowerment+heartbreak → Heartbreak, NOT Uplifting",
           "Heartbreak" in m and "Uplifting" not in m, m)

    # Option A: joyful, no competitor → Uplifting
    c = classify(analysis(audience="G", has_refs=False, moods=["joy", "celebration"]))
    report("VIBE-5: joyful no competitor → Uplifting", "Uplifting" in matched_labels(c), matched_labels(c))

    # Option A: joy + anger → NOT Uplifting (aggressive excludes); Late Night fires
    c = classify(analysis(audience="PG", has_refs=False, moods=["joy", "anger", "party"]))
    m = matched_labels(c)
    report("VIBE-6 (Option A): joy+anger → Late Night, NOT Uplifting",
           "Late Night" in m and "Uplifting" not in m, m)

    # Late Night via party mood
    c = classify(analysis(audience="PG", has_refs=False, moods=["party", "adventure"]))
    report("VIBE-7: party mood → Late Night", "Late Night" in matched_labels(c), matched_labels(c))

    # Specific Faith (clean) is excluded from Corporate + Faith Neutral, but a
    # clean gospel track can still be Radio / Wedding / Kids Event / Ultraclean.
    c = classify(analysis(audience="G", has_refs=True, referenced_religions=["islam"],
                          moods=["reflection"]))
    m = matched_labels(c)
    report("VIBE-8: Specific Faith (clean) → NOT Corporate, NOT Faith Neutral",
           "Corporate" not in m and "Faith Neutral" not in m, m)
    report("VIBE-8b: Specific Faith (clean) → still Radio + Wedding",
           {"Radio", "Wedding"} <= m, m)


# ── §6.7 Clean/dirty variant ─────────────────────────────────────────────────

def test_clean_variant():
    print("\n=== §6.7 Clean/dirty variant ===")

    # PG-13 original → Moderate; clean edit → Clean (rating PG-13→PG, expr cleared)
    dirty = classify(analysis(audience="PG-13", severities=["mild"], has_refs=False))
    clean = classify(analysis(audience="PG-13", severities=["mild"], has_refs=False),
                     lyric_variant_kind="clean")
    report("VAR-1: clean variant clears word-level signals (no profanity_flag)",
           "profanity_flag" in dirty.atomic_tags and "profanity_flag" not in clean.atomic_tags,
           f"dirty={dirty.atomic_tags} clean={clean.atomic_tags}")
    report("VAR-2: clean variant drops level (PG-13+Mild → ≤ Mild)",
           dirty.explicit_level == "Moderate" and clean.explicit_level in ("Clean", "Mild"),
           f"dirty={dirty.explicit_level} clean={clean.explicit_level}")


# ── Fixture integration (skip if gitignored fixtures absent) ─────────────────

def test_fixtures():
    print("\n=== Fixture integration (real Musixmatch payloads) ===")
    if not FIX_DIR.is_dir() or not any(FIX_DIR.glob("*.json")):
        print("  SKIP  test_data/musixmatch/ fixtures absent (gitignored) — synthetic tests above cover the logic.")
        return

    def load(slug):
        return json.loads((FIX_DIR / f"{slug}.json").read_text())

    # DaBaby — NC-17, strong severities, sexual/harassment/hate/illicit moderation
    rec = load("dababy_pop_that_thang")
    c = classify(rec.get("analysis"), rec.get("track"), rec.get("lyrics"))
    m = matched_labels(c)
    report("FIX-DaBaby: Explicit", c.explicit_level == "Explicit", c.explicit_level)
    report("FIX-DaBaby: Explicit → no clean-event vibes (incl. Faith Neutral)",
           {"Ultraclean", "Kids Event", "Radio", "Corporate", "Wedding",
            "Faith Neutral"}.isdisjoint(m), m)

    # Miley "Flowers" — PG, clean, heartbreak mood
    rec = load("miley_cyrus_flowers")
    c = classify(rec.get("analysis"), rec.get("track"), rec.get("lyrics"))
    m = matched_labels(c)
    report("FIX-Miley: Clean", c.explicit_level == "Clean", c.explicit_level)
    report("FIX-Miley: clean-event ladder + Heartbreak + Romantic, NOT Uplifting",
           {"Radio", "Corporate", "Wedding", "Faith Neutral", "Heartbreak",
            "Romantic"} <= m and "Uplifting" not in m and "Kids Event" not in m, m)

    # Warren G — R, violence, joy+anger → Late Night not Uplifting
    rec = load("warren_g_regulate")
    c = classify(rec.get("analysis"), rec.get("track"), rec.get("lyrics"))
    m = matched_labels(c)
    report("FIX-WarrenG: Explicit + Late Night, NOT Uplifting",
           c.explicit_level == "Explicit" and "Late Night" in m and "Uplifting" not in m, m)

    # Manish Vyas — analysis null → Not Analyzed
    rec = load("manish_vyas_shiva_shakti")
    c = classify(rec.get("analysis"), rec.get("track"), rec.get("lyrics"))
    report("FIX-ManishVyas: Not Analyzed (coverage gap)",
           c.explicit_level == "Not Analyzed" and not matched_labels(c), c.explicit_level)


# ── Run ──────────────────────────────────────────────────────────────────────

def test_clean_pool_override():
    """#16 (Stream A): a DJ-pool Clean / Super-Clean variant is clean by
    construction (the pool muted the words), so the derived explicit_level is
    forced to 'Clean' regardless of what the matched ORIGINAL recording's analysis
    reported. Locks cloud_app._derived_from_classification (post-classify override).

    Self-contained: synthetic analysis payload, no API."""
    print("\n=== #16 Clean / Super-Clean DJ-pool explicit override ===")
    import os as _os
    import tempfile as _tf
    _os.environ["SERVER_DB_PATH"] = str(Path(_tf.mkdtemp(prefix="lv_cl_")) / "srv.sqlite")
    _os.environ["LYRICVIBE_SEED_PATH"] = "/nonexistent/seed.json"
    _os.environ.pop("MUSIXMATCH_API_KEY", None)
    sys.path.insert(0, str(REPO / "src"))
    import cloud_app as c

    explicit = {"rating": {"audience": "R"},
                "moderation": {"needs_moderation": False, "categories": []}}
    track = {"commontrack_id": 7, "track_name": "X (Clean)", "artist_name": "A",
             "track_isrc": None, "track_rating": 50}

    d_dirty = c._derived_from_classification(track, explicit, None, file_clean_pool=False)
    report("CLEAN-1: explicit original → Explicit (no override)",
           d_dirty["explicit_level"] == "Explicit", d_dirty["explicit_level"])

    d_clean = c._derived_from_classification(track, explicit, "clean", file_clean_pool=True)
    report("CLEAN-2: clean-pool override → Clean",
           d_clean["explicit_level"] == "Clean", d_clean["explicit_level"])
    report("CLEAN-3: override records 'clean_pool_override' reason",
           "clean_pool_override" in d_clean["reasons"], d_clean["reasons"])

    # super-clean detected from the TITLE even when local_app didn't set variant_kind
    fp = c.classify_title_variant("X (Super Clean)")
    report("CLEAN-4: super-clean title detected as a clean variant",
           fp["is_clean_variant"], fp)
    report("CLEAN-5: _file_is_clean_pool honors a super-clean title (variant_kind=None)",
           c._file_is_clean_pool("X (Super Clean)", None))

    # missing analysis is NOT fabricated as Clean
    na = c._derived_from_classification(track, None, "clean", True)
    report("CLEAN-6: missing analysis stays 'Not Analyzed' (no fabricated Clean)",
           na["explicit_level"] == "Not Analyzed", na["explicit_level"])


if __name__ == "__main__":
    print("LyricVibe Classifier — spec §6 regression tests\n")
    test_explicitness_table()
    test_faith()
    test_vibes()
    test_clean_variant()
    test_clean_pool_override()
    test_fixtures()
    print(f"\n{'=' * 50}")
    print(f"Results: {passed} passed, {failed} failed, {passed + failed} total")
    if failed:
        print("STATUS: FAILURES DETECTED")
        sys.exit(1)
    print("STATUS: ALL TESTS PASSED")
    sys.exit(0)
