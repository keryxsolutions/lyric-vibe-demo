"""
LyricVibe Vibe Classifier — spec §6
====================================
Deterministic Musixmatch-analysis → vibe-tag classifier. **No LLM, no lyrics
text** (LEGAL-1). Implements the ratified §6 derivation chain::

    analysis.get payload → TrackProfile → atomic tags → explicit_level
                          → faith → 10 default vibes (positive polarity)

Consumes the payload shape produced by ``src/fetch_musixmatch.py`` — pass
``record["analysis"]`` (required), plus optional ``record["track"]`` (for the
``explicit`` flag) and ``record["lyrics"]`` (for ``lyrics_language``). Produces
label lists that ``src/metadata_writeback.py`` wraps into ``[LV: …]`` blocks.

This is the **single source of truth** for classification — it supersedes the
dead-schema ``classify_vibe`` formerly in ``tests/spec_validation.py``.

Value domains are pinned on the 1,514-track library scan
(``test_data/library_measurement/stats.json``). Keyword sets are centralized
below so they are trivially tunable as new vocabulary is observed (the scan
showed the API mood/theme vocab is non-exhaustive).
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

# ── Domains (spec §6.3, scan-confirmed) ──────────────────────────────────────

RATING_RANK = {"G": 0, "PG": 1, "PG-13": 2, "R": 3, "NC-17": 4}
# Severity bucket map. `extreme` is folded into `strong` (scan: 60 expressions /
# 22 tracks — a 4th level absent from the original fixtures).
SEVERITY_BUCKET = {
    "mild": "mild",
    "moderate": "moderate",
    "strong": "strong",
    "extreme": "strong",
}
CRITICAL_MODERATION = {
    "sexual/minors",
    "hate/threatening",
    "harassment/threatening",
    "violence/graphic",
    "self-harm/intent",
    "self-harm/instructions",
    "illicit/violent",
}
ADULT_MODERATION = {"sexual", "violence", "hate", "harassment", "illicit", "self-harm"}

# Moderation category → atomic tag (spec §6.2). Slurs/substance_use are defanged
# (no dedicated field) — hate→hate_speech, illicit→illicit_content instead.
_MOD_TAG = {
    "sexual": "sexual_content",
    "sexual/minors": "sexual_content",
    "violence": "violence",
    "violence/graphic": "violence",
    "illicit/violent": "violence",
    "hate": "hate_speech",
    "hate/threatening": "hate_speech",
    "harassment": "harassment",
    "harassment/threatening": "harassment",
    "illicit": "illicit_content",
    "self-harm": "self_harm",
    "self-harm/intent": "self_harm",
    "self-harm/instructions": "self_harm",
}

RATING_R_OR_NC17 = {"R", "NC-17"}
RATING_PG13_UP = {"PG-13", "R", "NC-17"}
RATING_CLEAN = {"G", "PG"}

# ── Mood / theme keyword sets (spec §6.5, pinned on the scan) ────────────────
# Moods match by exact token; themes by whole-word substring (see `_has_keyword`).
SAD_SET = {
    "heartbreak", "despair", "sorrow", "grief", "loss", "longing",
    "solitude", "melancholy", "nostalgia", "angst",
}
JOYFUL_SET = {"joy", "celebration", "hope", "happiness", "delight", "euphoria"}
CONFIDENCE_SET = {
    "empowerment", "inspiration", "freedom", "confidence", "strength", "aspiration",
}
AGGRESSIVE_SET = {"anger", "angst", "aggression"}  # angst also in SAD_SET (tunable)
NIGHTLIFE_MOODS = {"party", "adventure", "passion", "pleasure"}
NIGHTLIFE_THEME_KEYWORDS = ("nightlife", "club", "dance", "party")
ROMANTIC_MOODS = {"love", "affection", "devotion"}
ROMANTIC_THEME_KEYWORDS = ("romance", "romantic", "intimacy")

# The ten default vibes, in canonical/sidebar order. Positive polarity: every
# label means "this track FITS X". The first six are a clean-event strictness
# ladder (each distinguished by what it excludes); the last three are pure mood
# descriptors. Replaces the old mixed-polarity set where `Wedding Review` /
# `Kids Review` meant the *opposite* of fitness ("needs review").
DEFAULT_VIBES = [
    "Ultraclean",
    "Kids Event",
    "Radio",
    "Corporate",
    "Wedding",
    "Faith Neutral",
    "Uplifting",
    "Romantic",
    "Heartbreak",
    "Late Night",
]


@dataclass
class Classification:
    """Result of classifying one track."""

    analysis_status: str = "not_analyzed"  # analyzed | partial | not_analyzed
    explicit_level: str = "Not Analyzed"  # Clean|Mild|Moderate|Explicit|Uncertain|Not Analyzed
    atomic_tags: list[str] = field(default_factory=list)
    faith: list[str] = field(default_factory=list)  # e.g. ["Faith Neutral"] or ["Specific Faith","Faith Review"]
    vibes: list[dict] = field(default_factory=list)  # [{label, matched, reasons}]
    write_tags: list[str] = field(default_factory=list)  # matched default labels
    reasons: list[str] = field(default_factory=list)  # overall reason codes (no lyrics)


# ── Helpers ──────────────────────────────────────────────────────────────────


def _norm_list(xs: Optional[Iterable]) -> list[str]:
    return [str(x).strip().lower() for x in (xs or []) if str(x).strip()]


def _has_keyword(mood_tokens: set[str], theme_text: str, keywords: Iterable[str]) -> bool:
    """Moods match by exact token; themes by whole-word substring.

    Whole-word matching avoids the ``hope`` ⊆ ``hopelessness`` trap (a sad theme
    containing the joyful token ``hope``).
    """
    for kw in keywords:
        if kw in mood_tokens:
            return True
        if theme_text and re.search(rf"\b{re.escape(kw)}\b", theme_text):
            return True
    return False


def _not_analyzed() -> Classification:
    return Classification(
        analysis_status="not_analyzed",
        explicit_level="Not Analyzed",
        vibes=[{"label": v, "matched": False, "reasons": ["analysis_missing"]} for v in DEFAULT_VIBES],
        reasons=["analysis_missing"],
    )


# ── Explicitness decision table (spec §6.3) ──────────────────────────────────


def _derive_explicit_level(
    status: str,
    audience: Optional[str],
    critical_present: set[str],
    adult_present: set[str],
    has_strong: bool,
    has_moderate_sev: bool,
    has_mild: bool,
    has_unknown_sev: bool,
    expression_count: int,
) -> tuple[str, list[str]]:
    """First-match-wins priority table. Explicit-forcing rules win even on a
    `partial` profile (per §6.3 rule 1: 'Uncertain unless a later rule forces
    Explicit')."""
    # rule 0
    if status == "not_analyzed":
        return "Not Analyzed", ["analysis_missing"]
    # Explicit-forcing (rules 2–5)
    if critical_present:
        return "Explicit", [f"moderation.{sorted(critical_present)[0]}"]
    if audience in RATING_R_OR_NC17:
        return "Explicit", [f"rating_{(audience or '').lower().replace('-', '')}"]
    if has_strong:
        return "Explicit", ["explicit_expression_strong"]
    if len(adult_present) >= 2:
        return "Explicit", ["multiple_moderation_categories"]
    # rule 1: partial → Uncertain (only after Explicit checks)
    if status == "partial":
        return "Uncertain", ["analysis_partial"]
    # rule 6
    if has_unknown_sev and expression_count > 0:
        return "Uncertain", ["unknown_explicit_severity"]
    # rule 7
    if has_moderate_sev:
        return "Moderate", ["explicit_expression_moderate"]
    # rule 8
    if audience == "PG-13":
        return "Moderate", ["rating_pg13"]
    # rule 9
    if len(adult_present) == 1:
        return "Moderate", [f"moderation.{sorted(adult_present)[0]}"]
    # rule 10
    if has_mild and expression_count >= 2:
        return "Moderate", ["multiple_mild_expressions"]
    # rule 11
    if has_mild and expression_count == 1:
        return "Mild", ["single_mild_expression"]
    # rule 12
    no_hits = expression_count == 0 and not adult_present and not critical_present
    if audience in RATING_CLEAN and no_hits:
        return "Clean", [f"rating_{(audience or '').lower()}_no_hits"]
    # rule 13
    return "Uncertain", ["rating_unknown"]


# ── Main entry point ─────────────────────────────────────────────────────────


def classify(
    analysis: Optional[dict],
    track: Optional[dict] = None,
    lyrics: Optional[dict] = None,
    lyric_variant_kind: Optional[str] = None,
) -> Classification:
    """Classify one track. ``analysis`` is ``record["analysis"]`` from
    ``fetch_musixmatch`` (the object with rating/moderation/explicitness/religion/
    moods/themes/meaning). Returns a :class:`Classification`."""
    analysis = analysis or {}
    track = track or {}

    if not analysis:
        return _not_analyzed()

    reasons: list[str] = []

    # ── status: analyzed vs partial (rating or moderation missing) ──
    rating_obj = analysis.get("rating") or {}
    moderation_obj = analysis.get("moderation") or {}
    has_rating = bool(rating_obj) and "audience" in rating_obj
    has_moderation = bool(moderation_obj) and "categories" in moderation_obj
    status = "partial" if (not has_rating or not has_moderation) else "analyzed"

    audience = (rating_obj.get("audience") or "").strip() or None

    # ── moderation ──
    cats = moderation_obj.get("categories") or []
    present = [
        str(c.get("category")).lower() for c in cats if c.get("is_present")
    ]
    present_set = set(present)
    needs_moderation = bool(moderation_obj.get("needs_moderation"))
    critical_present = present_set & CRITICAL_MODERATION
    adult_present = present_set & ADULT_MODERATION

    # ── explicit expressions (§6.7: clean variant clears word-level signals) ──
    expressions = (analysis.get("explicitness") or {}).get("explicit_expressions") or []
    if lyric_variant_kind == "clean":
        expressions = []
    severities = _norm_list(e.get("severity") for e in expressions)
    sev_buckets = {SEVERITY_BUCKET[s] for s in severities if s in SEVERITY_BUCKET}
    expression_count = len(expressions)
    has_strong = "strong" in sev_buckets
    has_moderate_sev = "moderate" in sev_buckets
    has_mild = "mild" in sev_buckets
    has_unknown_sev = bool(severities) and any(s not in SEVERITY_BUCKET for s in severities)

    # ── §6.7 clean variant: rating adjusted down one rank (drops ~one band) ──
    eff_audience = audience
    if lyric_variant_kind == "clean" and audience in RATING_RANK:
        down = max(0, RATING_RANK[audience] - 1)
        eff_audience = next(k for k, v in RATING_RANK.items() if v == down)

    # ── explicit_level ──
    explicit_level, el_reasons = _derive_explicit_level(
        status, eff_audience, critical_present, adult_present,
        has_strong, has_moderate_sev, has_mild, has_unknown_sev, expression_count,
    )
    reasons += el_reasons

    # ── atomic tags (§6.2) ──
    atomic: list[str] = []
    if explicit_level == "Clean":
        atomic.append("language_clean")
    if explicit_level == "Explicit" or audience in RATING_R_OR_NC17:
        atomic.append("explicit_flag")
    # profanity_flag: any explicit expression present (NOT a reason-string match —
    # `reason` is free-text; spec §6.2).
    if expression_count > 0:
        atomic.append("profanity_flag")
    if needs_moderation or present_set:
        atomic.append("moderation_review")
    for cat in present_set:
        if cat in _MOD_TAG:
            atomic.append(_MOD_TAG[cat])
    if audience in RATING_PG13_UP or adult_present:
        atomic.append("adult_themes")

    # ── moods/themes → emotional-set membership ──
    mood_tokens = set(_norm_list((analysis.get("moods") or {}).get("main_moods")))
    theme_text = " ".join(
        _norm_list(
            t.get("theme")
            for t in (analysis.get("themes") or {}).get("main_themes") or []
        )
    )
    sad = _has_keyword(mood_tokens, theme_text, SAD_SET)
    joyful = _has_keyword(mood_tokens, theme_text, JOYFUL_SET)
    confidence = _has_keyword(mood_tokens, theme_text, CONFIDENCE_SET)
    aggressive = _has_keyword(mood_tokens, theme_text, AGGRESSIVE_SET)
    nightlife = _has_keyword(mood_tokens, theme_text, NIGHTLIFE_MOODS) or _has_keyword(
        set(), theme_text, NIGHTLIFE_THEME_KEYWORDS
    )
    romantic = _has_keyword(mood_tokens, theme_text, ROMANTIC_MOODS) or _has_keyword(
        set(), theme_text, ROMANTIC_THEME_KEYWORDS
    )

    if sad:
        atomic += ["mood_sad", "mood_longing"]
    if joyful:
        atomic.append("mood_joyful")
    if "celebration" in mood_tokens or "party" in mood_tokens:
        atomic.append("mood_celebration")
    if confidence:
        atomic.append("mood_confidence")
    if aggressive:
        atomic.append("mood_aggressive")
    if nightlife:
        atomic += ["theme_nightlife", "theme_club"]
    if romantic:
        atomic.append("theme_romantic")

    # ── faith (§6.4 — religion.has_references authoritative) ──
    religion_obj = analysis.get("religion") or {}
    has_refs = religion_obj.get("has_references")
    if has_refs is None:
        # religion dimension missing → can't assert neutral
        faith = ["Faith Review"]
        atomic.append("faith_unknown")
        reasons.append("religion_missing")
    elif has_refs is False:
        faith = ["Faith Neutral"]
        atomic.append("faith_neutral")
    else:  # True — referenced_religions empty or not (Spiritual collapses, §6.4)
        faith = ["Specific Faith", "Faith Review"]
        atomic += ["theme_faith_specific", "faith_review"]
        reasons.append("religion_reference")

    # ── the ten default vibes (§6.5 — positive-polarity event fitness) ──
    # Every vibe means "this track FITS X". The clean-event vibes all require
    # analysis_status == "analyzed": a partial / not-analyzed track makes no
    # positive safety claim and routes to the Review Queue instead (§6.1).
    any_moderation_hit = bool(present_set)
    analyzed = status == "analyzed"
    clean = explicit_level == "Clean"
    no_mod = not any_moderation_hit
    no_adult = "adult_themes" not in atomic
    no_expressions = expression_count == 0
    no_serious_mod = not adult_present and not critical_present
    hate_or_harassment = bool(
        present_set & {"hate", "hate/threatening", "harassment", "harassment/threatening"}
    )
    specific_faith = "Specific Faith" in faith
    faith_neutral = "Faith Neutral" in faith

    matched = {
        # ── clean-event strictness ladder (each differs by what it excludes) ──
        # Ultraclean: nothing flagged at all — plays literally anywhere.
        "Ultraclean": analyzed and clean and no_mod and no_adult and no_expressions and not aggressive,
        # Kids Event: clean + nothing adult + non-aggressive + no romance.
        "Kids Event": analyzed and clean and no_mod and no_adult and not aggressive and not romantic,
        # Radio: FCC-broadcast — clean language, but romance / mild adult themes OK.
        "Radio": analyzed and clean and no_serious_mod,
        # Corporate: brand-safe & non-divisive — excludes specific-faith content.
        "Corporate": analyzed and clean and no_mod and not aggressive and not specific_faith,
        # Wedding: clean + non-aggressive; welcomes romance, celebration, faith.
        "Wedding": analyzed and clean and no_mod and not aggressive,
        # Faith Neutral: no religious references AND clean AND no hate/harassment.
        "Faith Neutral": analyzed and clean and faith_neutral and not hate_or_harassment,
        # ── mood vibes (pure descriptors — no safety gate) ──
        # Uplifting only if positive AND no sad/aggressive competitor (Option A).
        "Uplifting": (joyful or confidence) and not sad and not aggressive,
        # Romantic: love/affection/devotion mood or romance/intimacy theme (pure descriptor).
        "Romantic": romantic,
        "Heartbreak": sad,
        "Late Night": nightlife or aggressive,
    }

    vibes: list[dict] = []
    for label in DEFAULT_VIBES:
        vibes.append({"label": label, "matched": bool(matched[label])})
    write_tags = [v["label"] for v in vibes if v["matched"]]

    # de-dup atomic tags, preserve order
    seen: set[str] = set()
    atomic = [t for t in atomic if not (t in seen or seen.add(t))]

    return Classification(
        analysis_status=status,
        explicit_level=explicit_level,
        atomic_tags=atomic,
        faith=faith,
        vibes=vibes,
        write_tags=write_tags,
        reasons=reasons,
    )


# ── CLI: classify a fixture file for quick manual checks ─────────────────────


def _main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: classifier.py <fixture.json> [clean|dirty|original]", file=sys.stderr)
        return 2
    path = Path(argv[1])
    variant = argv[2] if len(argv) > 2 else None
    rec = json.loads(path.read_text())
    c = classify(rec.get("analysis"), rec.get("track"), rec.get("lyrics"), variant)
    print(f"track:   {rec.get('title')} — {rec.get('artist')}")
    print(f"status:  {c.analysis_status}  |  explicit_level: {c.explicit_level}")
    print(f"faith:   {c.faith}")
    print(f"atomic:  {c.atomic_tags}")
    print(f"vibes:   {[v['label'] for v in c.vibes if v['matched']]}")
    print(f"reasons: {c.reasons}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
