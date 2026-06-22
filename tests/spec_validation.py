"""
LyricVibe QA Plan — Isolated Specification Validation Tests
Validates the logic defined in docs/qa/lyricvibe_qa_isolated_validation_plan_v0.2.md
without requiring any built product.
"""

import json
import re
import sys

passed = 0
failed = 0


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


# ── Managed Block Logic ─────────────────────────────────────────────────────

LV_OPEN = "[LV:"
LV_CLOSE = "]"
LV_RE = re.compile(r"\[LV:\s*(.*?)\s*\]", re.DOTALL)


def lv_insert(comment: str, tags: str, sep: str = " ") -> str:
    """MB-001: Insert a new [LV: ...] block into a comment field."""
    if LV_RE.search(comment):
        raise ValueError("LV block already exists; use update instead")
    block = f"{LV_OPEN} {tags}{LV_CLOSE}"
    if not comment.strip():
        return block
    return f"{block}{sep}{comment}"


def lv_update(comment: str, new_tags: str, sep: str = " ") -> str:
    """MB-002: Update an existing [LV: ...] block, preserving surrounding content."""
    match = LV_RE.search(comment)
    if not match:
        raise ValueError("No LV block found")
    before = comment[: match.start()]
    after = comment[match.end() :]
    # Clean leading separator from after
    after_stripped = after.lstrip(" |")
    if after_stripped and after and after[0] == " ":
        after_stripped = " " + after_stripped
    new_block = f"{LV_OPEN} {new_tags}{LV_CLOSE}"
    parts = [new_block]
    if after_stripped:
        parts.append(after_stripped)
    result = (sep + sep).join(p) if sep == "|" else f"{new_block}{sep}{after_stripped}"
    if before.strip():
        result = before.strip() + sep + result
    return result


def lv_remove(comment: str, sep: str = " | ") -> str:
    """MB-004: Remove [LV: ...] block, leaving surrounding content intact."""
    match = LV_RE.search(comment)
    if not match:
        raise ValueError("No LV block found")
    before = comment[: match.start()].strip()
    after = comment[match.end() :].strip()
    # Clean leading/trailing separators
    before = re.sub(r"[\s|]+$", "", before)
    after = re.sub(r"^[\s|]+", "", after)
    parts = [p for p in [before, after] if p]
    return sep.join(parts)


def lv_is_malformed(comment: str) -> bool:
    """MB-005: Detect malformed LV blocks (missing close marker, etc.)."""
    # Check for [LV: without closing ]
    if re.search(r"\[LV:", comment) and not re.search(r"\[LV:.*?\]", comment):
        return True
    # Check for nested or duplicate blocks
    blocks = LV_RE.findall(comment)
    if len(blocks) > 1:
        return True
    return False


class TestManagedBlock:
    def run(self):
        print("\n=== Section 3: Managed Block Tests ===")

        # MB-001: Insert new LV block
        result = lv_insert("8A | Energy 7", "Wedding | Heartbreak")
        ok = "[LV: Wedding | Heartbreak]" in result and "8A | Energy 7" in result
        report("MB-001: Insert new LV block", ok, f"Got: {result!r}")

        # MB-001 edge: Insert into empty comment
        result = lv_insert("", "Wedding")
        ok = result == "[LV: Wedding]"
        report("MB-001 edge: Insert into empty comment", ok, f"Got: {result!r}")

        # MB-001 edge: Insert raises if block already exists
        try:
            lv_insert("[LV: Wedding] existing", "New")
            report("MB-001 edge: Raises on existing block", False, "No exception raised")
        except ValueError:
            report("MB-001 edge: Raises on existing block", True)

        # MB-002: Update existing LV block only
        comment = "[LV: Wedding | Heartbreak] | 8A | Energy 7"
        result = lv_update(comment, "Wedding | Faith Neutral")
        ok = (
            "[LV: Wedding | Faith Neutral]" in result
            and "8A | Energy 7" in result
            and "Heartbreak" not in result
        )
        report("MB-002: Update existing LV block only", ok, f"Got: {result!r}")

        # MB-002 edge: Update preserves content before LV block
        comment = "MIK Result | [LV: Wedding] | Energy 7"
        result = lv_update(comment, "Corporate")
        ok = "MIK Result" in result and "Energy 7" in result and "Wedding" not in result
        report("MB-002 edge: Preserves content before block", ok, f"Got: {result!r}")

        # MB-002 edge: Update raises if no block exists
        try:
            lv_update("8A | Energy 7", "Wedding")
            report("MB-002 edge: Raises on missing block", False, "No exception raised")
        except ValueError:
            report("MB-002 edge: Raises on missing block", True)

        # MB-003: Preserve content after LV block
        # Simulate Mixed In Key appending after LV block
        comment = "[LV: Wedding | Heartbreak] | 8A | Energy 7"
        result = lv_update(comment, "Wedding | Heartbreak")  # Same tags, just re-write
        mik_preserved = "8A | Energy 7" in result
        report("MB-003: Preserve content after LV block (MIK data)", mik_preserved, f"Got: {result!r}")

        # MB-003 edge: Non-LV content never modified during insert
        comment = "8A | Energy 7 | user notes here"
        result = lv_insert(comment, "Wedding")
        original_content_intact = "8A | Energy 7 | user notes here" in result
        report("MB-003 edge: Original content untouched on insert", original_content_intact, f"Got: {result!r}")

        # MB-004: Remove LV block
        comment = "[LV: Wedding] | user notes"
        result = lv_remove(comment)
        ok = "[LV:" not in result and "user notes" in result and "Wedding" not in result
        report("MB-004: Remove LV block", ok, f"Got: {result!r}")

        # MB-004 edge: Remove from middle of comment
        comment = "prefix | [LV: Wedding] | suffix"
        result = lv_remove(comment)
        ok = "[LV:" not in result and "prefix" in result and "suffix" in result
        report("MB-004 edge: Remove from middle of comment", ok, f"Got: {result!r}")

        # MB-004 edge: Remove leaves clean separators
        comment = "[LV: Wedding] | "
        result = lv_remove(comment)
        ok = result.strip() == "" or "[LV:" not in result
        report("MB-004 edge: Remove leaves clean string", ok, f"Got: {result!r}")

        # MB-004 edge: Remove raises if no block
        try:
            lv_remove("just a comment")
            report("MB-004 edge: Raises on missing block", False)
        except ValueError:
            report("MB-004 edge: Raises on missing block", True)

        # MB-005: Malformed LV block — missing close marker
        malformed = "[LV: Wedding | Heartbreak"
        ok = lv_is_malformed(malformed)
        report("MB-005: Detect missing close marker", ok, f"Input: {malformed!r}")

        # MB-005 edge: Well-formed block is NOT malformed
        wellformed = "[LV: Wedding | Heartbreak]"
        ok = not lv_is_malformed(wellformed)
        report("MB-005 edge: Well-formed not flagged", ok, f"Input: {wellformed!r}")

        # MB-005 edge: Duplicate blocks detected
        dup = "[LV: Wedding] some text [LV: Heartbreak]"
        ok = lv_is_malformed(dup)
        report("MB-005 edge: Duplicate blocks detected", ok, f"Input: {dup!r}")

        # MB-005 edge: No LV at all is not malformed
        no_lv = "8A | Energy 7"
        ok = not lv_is_malformed(no_lv)
        report("MB-005 edge: No LV block not malformed", ok)

        # MB-005 edge: Nested brackets
        nested = "[LV: Wedding [OK]]"
        # This should parse correctly since inner brackets are content
        ok = not lv_is_malformed(nested)
        report("MB-005 edge: Inner brackets not malformed", ok, f"Input: {nested!r}")


# ── Vibe Logic Tests ────────────────────────────────────────────────────────
# MOVED: vibe classification now lives in ``src/classifier.py`` (spec §6) and
# is tested against real Musixmatch fixtures in ``tests/test_classifier.py``.
# The dead-schema classify_vibe that lived here ({Profanity: {level, confidence}})
# did not match real API fields and has been removed (2026-06-16).

# ── Telemetry Privacy Tests ─────────────────────────────────────────────────

PROHIBITED_FIELDS = {
    "lyrics",
    "transcript",
    "translation",
    "audio_sample",
    "vocal_stem",
    "file_path",
    "filename",
    "local_path",
}

REQUIRED_REASON_CODES = {
    "wrong_track_match",
    "wrong_variant_match",
    "asr_transcription_error",
    "foreign_language_slang_missed",
    "translation_misleading",
    "rubric_disagreement",
    "category_missing",
    "false_positive_context",
    "false_negative_context",
    "metadata_write_issue",
}

ALLOWED_TELEMETRY_FIELDS = {
    "before_scores",
    "after_scores",
    "reason_code",
    "model_version",
    "taxonomy_version",
    "match_id",
    "match_confidence",
    "profile_id",
    "vibe_id",
}


class TestTelemetryPrivacy:
    def run(self):
        print("\n=== Section 12: Disagreement Telemetry Tests ===")

        # Verify all required reason codes are present
        report("Telem-001: All 10 required reason codes defined", len(REQUIRED_REASON_CODES) == 10)

        # Verify reason codes match spec exactly
        spec_codes = {
            "wrong_track_match",
            "wrong_variant_match",
            "asr_transcription_error",
            "foreign_language_slang_missed",
            "translation_misleading",
            "rubric_disagreement",
            "category_missing",
            "false_positive_context",
            "false_negative_context",
            "metadata_write_issue",
        }
        report("Telem-002: Reason codes match spec", REQUIRED_REASON_CODES == spec_codes)

        # Verify prohibited fields are disjoint from allowed fields
        overlap = PROHIBITED_FIELDS & ALLOWED_TELEMETRY_FIELDS
        report("Telem-003: No overlap between allowed and prohibited fields", len(overlap) == 0, f"Overlap: {overlap}")

        # Simulate a telemetry payload and verify it contains no prohibited data
        sample_payload = {
            "before_scores": {"Profanity": {"level": 0, "confidence": 0.9}},
            "after_scores": {"Profanity": {"level": 1, "confidence": 0.85}},
            "reason_code": "rubric_disagreement",
            "model_version": "v0.2",
            "taxonomy_version": "v1.0",
            "match_id": "abc123",
            "match_confidence": 0.95,
            "profile_id": "user-42",
            "vibe_id": "wedding-ok",
        }
        has_prohibited = any(k in PROHIBITED_FIELDS for k in sample_payload.keys())
        report("Telem-004: Sample payload contains no prohibited fields", not has_prohibited)

        # Verify payload doesn't accidentally contain prohibited data in values
        payload_str = json.dumps(sample_payload).lower()
        leaked = [f for f in PROHIBITED_FIELDS if f in payload_str]
        report("Telem-005: No prohibited field names in payload values", len(leaked) == 0, f"Found: {leaked}")


class TestCloudLedgerPrivacy:
    def run(self):
        print("\n=== Section 13: Cloud Ledger Privacy Tests ===")

        # Define what server payloads must NEVER contain
        prohibited_payload_content = [
            "file_path",
            "filename",
            "lyric_text",
            "transcript_text",
            "translation_text",
            "audio_samples",
            "vocal_stem_refs",
            "user_freeform_evidence_when_metadata_only",
        ]

        # Simulate a valid cloud ledger payload
        valid_payload = {
            "match_id": "rec-12345",
            "confidence": 0.92,
            "classifier_scores": {
                "Profanity": {"level": 0, "confidence": 0.94},
                "Sexual_Content": {"level": 0, "confidence": 0.91},
            },
            "vibe_result": "Wedding",
            "model_version": "v0.2",
            "taxonomy_version": "v1.0",
        }

        payload_str = json.dumps(valid_payload).lower()
        found = [p for p in prohibited_payload_content if p.lower() in payload_str]
        report("Cloud-001: Valid payload excludes all prohibited content", len(found) == 0, f"Found: {found}")

        # Verify that a bad payload IS caught (negative test)
        bad_payload = {
            "match_id": "rec-12345",
            "filename": "track.mp3",
            "lyric_text": "some lyrics here",
        }
        bad_str = json.dumps(bad_payload).lower()
        bad_found = [p for p in prohibited_payload_content if p.lower() in bad_str]
        report("Cloud-002: Validator catches prohibited content in bad payload", len(bad_found) == 2, f"Caught: {bad_found}")

        # Edge: Verify path-like patterns are absent
        valid_payload_with_scores = {
            "match_id": "rec-67890",
            "classifier_scores": {"Profanity": {"level": 0, "confidence": 0.95}},
        }
        payload_str = json.dumps(valid_payload_with_scores)
        has_path = any(pattern in payload_str for pattern in ["/", "\\", ".mp3", ".flac", ".m4a"])
        report("Cloud-003: No file paths or extensions in payload", not has_path)


# ── Run all ──────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("LyricVibe QA Spec Validation — Isolated Tests\n")

    TestManagedBlock().run()
    TestTelemetryPrivacy().run()
    TestCloudLedgerPrivacy().run()

    print(f"\n{'='*50}")
    print(f"Results: {passed} passed, {failed} failed, {passed + failed} total")
    if failed:
        print("STATUS: FAILURES DETECTED")
        sys.exit(1)
    else:
        print("STATUS: ALL TESTS PASSED")
        sys.exit(0)
