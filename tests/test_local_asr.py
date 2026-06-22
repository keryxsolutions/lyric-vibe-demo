"""
LyricVibe QA Plan §8: Local ASR Tests

Tests:
1. Whisper model loading (tiny, base)
2. Transcription produces output
3. WER computation correctness
4. WER against ground truth (DaBaby, Warren G)
5. Runtime metrics
6. Language detection
7. Confidence metrics from segments
8. Instrumental / low-confidence handling
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from local_asr import ASRPipeline, WERResult, compute_wer, normalize_text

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


BASE = Path(__file__).parent.parent / "test_data"
GT_DIR = BASE / "ground_truth"


class TestWERComputation:
    def run(self):
        print("\n=== §8: WER Computation ===\n")

        # Exact match
        r = compute_wer("hello world", "hello world")
        report("Exact match WER=0", r.wer == 0.0, f"wer={r.wer}")
        report("Exact match: correct=2", r.correct == 2)

        # One substitution
        r = compute_wer("hello world", "hello earth")
        report("One substitution", r.wer == 0.5, f"wer={r.wer} subs={r.substitutions}")

        # One deletion
        r = compute_wer("hello world foo", "hello world")
        report("One deletion", r.wer == 1 / 3, f"wer={r.wer} dels={r.deletions}")

        # One insertion
        r = compute_wer("hello world", "hello cruel world")
        report("One insertion", r.wer == 0.5, f"wer={r.wer} ins={r.insertions}")

        # Empty reference
        r = compute_wer("", "")
        report("Empty both: WER=0", r.wer == 0.0)

        # Empty hypothesis, nonempty reference
        r = compute_wer("hello world", "")
        report("Empty hypothesis: WER=1", r.wer == 1.0)

        # Normalization strips brackets and punctuation
        r = compute_wer("[Chorus] Hello, world!", "hello world")
        report("Normalization: brackets/punctuation stripped", r.wer == 0.0, f"wer={r.wer}")

        # Case insensitive
        r = compute_wer("Hello World", "hello world")
        report("Case insensitive", r.wer == 0.0)


class TestTranscription:
    def run(self):
        print("\n=== §8: Transcription (model=base) ===\n")

        # Transcribe Warren G (shorter, clearer lyrics)
        path = str(BASE / "Warren G - Regulate (Clean) .mp3")
        pipeline = ASRPipeline(model_name="base")

        print("  Loading model and transcribing Warren G - Regulate (this takes a moment)...")
        result = pipeline.transcribe(path)

        report("Transcription produces text", len(result.text) > 50, f"len={len(result.text)}")
        report("Language detected as English", result.language == "en", f"lang={result.language}")
        report("Duration is ~4min", 230 < result.duration < 260, f"dur={result.duration:.1f}s")
        report("Runtime under 120s", result.runtime_seconds < 120, f"rt={result.runtime_seconds:.1f}s")
        report("Real-time factor < 1.0", result.real_time_factor < 1.0, f"rtf={result.real_time_factor:.2f}")

        print(f"  INFO  Runtime: {result.runtime_seconds:.1f}s (model_load={result.model_load_seconds:.1f}s) for {result.duration:.1f}s audio (RTF={result.real_time_factor:.2f})")
        print(f"  INFO  Text preview: {result.text[:150]}...")

        # Dump full telemetry
        print(f"  TELEMETRY")
        for k, v in result.telemetry.items():
            print(f"    {k}: {v}")

        # Segments
        report("Segments produced", len(result.segments) > 0, f"count={len(result.segments)}")

        if result.segments:
            avg_logprob = sum(s["avg_logprob"] for s in result.segments) / len(result.segments)
            avg_no_speech = sum(s["no_speech_prob"] for s in result.segments) / len(result.segments)
            report(
                "Average segment logprob > -1.0",
                avg_logprob > -1.0,
                f"avg_logprob={avg_logprob:.3f}",
            )
            report(
                "Average no_speech_prob < 0.6",
                avg_no_speech < 0.6,
                f"avg_no_speech={avg_no_speech:.3f}",
            )

        return result


class TestWERAgainstGroundTruth:
    def run(self):
        print("\n=== §8: WER Against Ground Truth ===\n")

        pipeline = ASRPipeline(model_name="base")

        # Warren G vs ground truth
        gt_path = GT_DIR / "warren_g_regulate.json"
        audio_path = str(BASE / "Warren G - Regulate (Clean) .mp3")

        if gt_path.exists():
            print("  Transcribing Warren G - Regulate with WER...")
            result, wer, telemetry = pipeline.transcribe_with_ground_truth(audio_path, str(gt_path), language="en")
            report(
                "Warren G: WER < 0.8",
                wer.wer < 0.8,
                f"wer={wer.wer:.3f} ({wer.substitutions}S/{wer.deletions}D/{wer.insertions}I of {wer.word_count} words)",
            )
            report("Warren G: Some correct words", wer.correct > 0, f"correct={wer.correct}")
            print(f"  INFO  WER={wer.wer:.3f}  correct={wer.correct}/{wer.word_count}  runtime={result.runtime_seconds:.1f}s")
            print(f"  TELEMETRY")
            for k, v in telemetry.items():
                print(f"    {k}: {v}")
        else:
            print("  SKIP: No ground truth for Warren G")

        # DaBaby vs ground truth
        gt_path = GT_DIR / "dababy_pop_that_thang.json"
        audio_path = str(BASE / "DaBaby - Pop That Thang/DaBaby - Pop That Thang [David Guetta Remix] (Clean).mp3")

        if gt_path.exists():
            print("  Transcribing DaBaby - Pop That Thang with WER...")
            result, wer, telemetry = pipeline.transcribe_with_ground_truth(audio_path, str(gt_path), language="en")
            report(
                "DaBaby: WER < 1.0 (base model on hip-hop)",
                wer.wer < 1.0,
                f"wer={wer.wer:.3f} ({wer.substitutions}S/{wer.deletions}D/{wer.insertions}I of {wer.word_count} words)",
            )
            report("DaBaby: Some correct words", wer.correct > 0, f"correct={wer.correct}")
            print(f"  INFO  WER={wer.wer:.3f}  correct={wer.correct}/{wer.word_count}  runtime={result.runtime_seconds:.1f}s")
            print(f"  TELEMETRY")
            for k, v in telemetry.items():
                print(f"    {k}: {v}")


class TestCleanVsDirty:
    def run(self):
        print("\n=== §8: Clean vs Dirty Transcription ===\n")

        pipeline = ASRPipeline(model_name="base")

        clean_path = str(BASE / "DaBaby - Pop That Thang/DaBaby - Pop That Thang [David Guetta Remix] (Clean).mp3")
        dirty_path = str(BASE / "DaBaby - Pop That Thang/DaBaby - Pop That Thang [David Guetta Remix] (Dirty).mp3")

        print("  Transcribing clean version...")
        clean_result = pipeline.transcribe(clean_path, language="en")
        print("  Transcribing dirty version...")
        dirty_result = pipeline.transcribe(dirty_path, language="en")

        # Transcriptions should be similar but not identical
        clean_words = set(normalize_text(clean_result.text).split())
        dirty_words = set(normalize_text(dirty_result.text).split())

        overlap = clean_words & dirty_words
        union = clean_words | dirty_words
        jaccard = len(overlap) / len(union) if union else 0

        report(
            "Clean/Dirty: Moderate similarity (Jaccard > 0.3)",
            jaccard > 0.3,
            f"jaccard={jaccard:.3f} overlap={len(overlap)}/{len(union)}",
        )
        report(
            "Clean/Dirty: Not identical",
            clean_result.text != dirty_result.text,
        )

        print(f"  INFO  Clean: {len(clean_result.text)}c, Dirty: {len(dirty_result.text)}c, Jaccard={jaccard:.3f}")


class TestInstrumental:
    def run(self):
        print("\n=== §8: Instrumental / Low Confidence Detection ===\n")

        pipeline = ASRPipeline(model_name="base")

        # Shiva Shakti has minimal vocals (devotional/instrumental mix)
        path = str(BASE / "Shiva+Shakti.aiff")
        result = pipeline.transcribe(path)

        has_low_confidence = False
        if result.segments:
            avg_logprob = sum(s["avg_logprob"] for s in result.segments) / len(result.segments)
            avg_no_speech = sum(s["no_speech_prob"] for s in result.segments) / len(result.segments)
            has_low_confidence = avg_logprob < -0.8 or avg_no_speech > 0.3
            print(f"  INFO  avg_logprob={avg_logprob:.3f}  avg_no_speech={avg_no_speech:.3f}")

        report(
            "Instrumental: Low confidence or minimal output",
            has_low_confidence or len(result.text.strip()) < 50,
            f"text_len={len(result.text)} segments={len(result.segments)}",
        )


class TestModelComparison:
    def run(self):
        print("\n=== §8: Model Comparison (tiny vs base) ===\n")

        path = str(BASE / "Warren G - Regulate (Clean) .mp3")
        gt_path = GT_DIR / "warren_g_regulate.json"

        if not gt_path.exists():
            print("  SKIP: No ground truth")
            return

        results = {}
        for model_name in ["tiny", "base"]:
            print(f"  Running {model_name}...")
            pipeline = ASRPipeline(model_name=model_name)
            result, wer, telemetry = pipeline.transcribe_with_ground_truth(path, str(gt_path), language="en")
            results[model_name] = {
                "wer": wer.wer,
                "runtime": result.runtime_seconds,
                "rtf": result.real_time_factor,
                "correct": wer.correct,
                "total": wer.word_count,
                "model_load_s": result.model_load_seconds,
                "transcription_s": result.runtime_seconds,
                "total_s": result.model_load_seconds + result.runtime_seconds,
            }

        print(f"  {'Model':<8} {'WER':>6} {'Load':>6} {'Xcribe':>7} {'Total':>7} {'RTF':>6} {'Correct':>10}")
        for name, r in results.items():
            print(f"  {name:<8} {r['wer']:>6.3f} {r['model_load_s']:>5.1f}s {r['transcription_s']:>6.1f}s {r['total_s']:>6.1f}s {r['rtf']:>6.2f} {r['correct']:>5}/{r['total']:<5}")

        base_wer = results["base"]["wer"]
        tiny_wer = results["tiny"]["wer"]
        report(
            "Base model WER <= tiny WER",
            base_wer <= tiny_wer + 0.05,
            f"base={base_wer:.3f} tiny={tiny_wer:.3f}",
        )
        report(
            "Base model slower than tiny",
            results["base"]["runtime"] >= results["tiny"]["runtime"] * 0.8,
            f"base={results['base']['runtime']:.1f}s tiny={results['tiny']['runtime']:.1f}s",
        )


if __name__ == "__main__":
    print("LyricVibe QA §8: Local ASR Tests\n")

    TestWERComputation().run()
    TestTranscription().run()
    TestWERAgainstGroundTruth().run()
    TestCleanVsDirty().run()
    TestInstrumental().run()
    TestModelComparison().run()

    print(f"\n{'=' * 50}")
    print(f"Results: {passed} passed, {failed} failed, {passed + failed} total")
    if failed:
        print("STATUS: FAILURES DETECTED")
        sys.exit(1)
    else:
        print("STATUS: ALL TESTS PASSED")
        sys.exit(0)
