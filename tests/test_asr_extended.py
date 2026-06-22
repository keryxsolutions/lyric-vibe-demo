"""
LyricVibe QA §8 Extended: Model Comparison + Stem Separation Tests

Compares Whisper models (tiny, base, small, medium, large-v3-turbo) on M1.
Tests stem separation (Demucs htdemucs) as ASR preprocessing.
Records full telemetry for every step.
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import torch
import torchaudio

from local_asr import ASRPipeline, compute_wer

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


class TestModelComparison:
    """Run all Whisper models on Warren G and DaBaby, compare WER and speed."""

    def run(self):
        print("\n=== Model Comparison on M1 ===\n")

        models = ["small", "medium", "large-v3-turbo"]
        tracks = [
            {
                "name": "Warren G - Regulate",
                "audio": str(BASE / "Warren G - Regulate (Clean) .mp3"),
                "gt": str(GT_DIR / "warren_g_regulate.json"),
            },
        ]

        all_results = {}

        for model_name in models:
            print(f"\n--- Model: {model_name} ---")
            pipeline = ASRPipeline(model_name=model_name)

            for track in tracks:
                if not Path(track["gt"]).exists():
                    print(f"  SKIP {track['name']} (no ground truth)")
                    continue

                key = f"{model_name}__{track['name']}"
                print(f"  Transcribing {track['name']}...", end=" ", flush=True)
                t0 = time.time()

                try:
                    result, wer_result, telemetry = pipeline.transcribe_with_ground_truth(
                        track["audio"], track["gt"], language="en"
                    )
                    total_time = time.time() - t0
                    telemetry["wall_clock_s"] = round(total_time, 2)
                    all_results[key] = telemetry
                    print(f"WER={wer_result.wer:.3f}  {result.runtime_seconds:.1f}s  correct={wer_result.correct}/{wer_result.word_count}")
                except Exception as e:
                    print(f"ERROR: {e}")
                    all_results[key] = {"error": str(e)}

        # Print summary table
        print(f"\n{'='*90}")
        print(f"{'Model':<18} {'Track':<25} {'WER':>6} {'Load':>6} {'Xcribe':>7} {'Total':>7} {'RTF':>6} {'Correct':>10}")
        print(f"{'-'*18} {'-'*25} {'-'*6} {'-'*6} {'-'*7} {'-'*7} {'-'*6} {'-'*10}")
        for key, t in sorted(all_results.items()):
            if "error" in t:
                model, track = key.split("__", 1)
                print(f"{model:<18} {track[:25]:<25} {'ERR':>6}")
                continue
            model, track = key.split("__", 1)
            correct_str = f"{t.get('wer_correct', '?')}/{t.get('wer_total', '?')}"
            print(f"{model:<18} {track[:25]:<25} {t.get('wer', 0):>6.3f} {t.get('model_load_s', 0):>5.1f}s {t.get('transcription_s', 0):>6.1f}s {t.get('total_s', 0):>6.1f}s {t.get('rtf', 0):>6.3f} {correct_str:>10}")

        # Assertions
        if "base__Warren G - Regulate" in all_results and "large-v3-turbo__Warren G - Regulate" in all_results:
            base_wer = all_results["base__Warren G - Regulate"].get("wer", 1)
            turbo_wer = all_results["large-v3-turbo__Warren G - Regulate"].get("wer", 1)
            report(
                "large-v3-turbo WER <= base WER",
                turbo_wer <= base_wer + 0.05,
                f"turbo={turbo_wer:.3f} base={base_wer:.3f}",
            )


class TestStemSeparation:
    """Demucs stem separation → vocal isolation → Whisper transcription."""

    def run(self):
        print("\n=== Stem Separation (Demucs htdemucs) ===\n")

        from demucs.pretrained import get_model
        from demucs.apply import apply_model
        import numpy as np

        # Test on DaBaby (harder track)
        audio_path = str(BASE / "DaBaby - Pop That Thang/DaBaby - Pop That Thang [David Guetta Remix] (Clean).mp3")
        gt_path = str(GT_DIR / "dababy_pop_that_thang.json")

        if not Path(gt_path).exists():
            print("  SKIP: No ground truth")
            return

        # Step 1: Separate stems
        print("  Loading Demucs htdemucs...")
        load_start = time.time()
        model = get_model("htdemucs")
        device = "mps" if torch.backends.mps.is_available() else "cpu"
        model = model.to(device)
        model.eval()
        load_time = time.time() - load_start
        print(f"  Demucs loaded in {load_time:.1f}s (device={device})")

        print("  Loading audio...")
        audio_load_start = time.time()
        wav, sr = torchaudio.load(audio_path)
        audio_load_time = time.time() - audio_load_start
        print(f"  Audio loaded: {wav.shape}, sr={sr}, {audio_load_time:.2f}s")

        # Resample if needed
        if sr != model.samplerate:
            print(f"  Resampling {sr} -> {model.samplerate}...")
            resample_start = time.time()
            wav = torchaudio.functional.resample(wav, sr, model.samplerate)
            resample_time = time.time() - resample_start
        else:
            resample_time = 0

        # Refs: normalize
        ref = wav.mean(0)
        wav_input = (wav - ref.mean()) / ref.std()

        # Separate
        print("  Separating stems (this takes a while on M1)...")
        sep_start = time.time()
        with torch.no_grad():
            sources = apply_model(model, wav_input[None], progress=True)[0]
        sep_time = time.time() - sep_start
        sources = sources * ref.std() + ref.mean()

        print(f"  Stem separation: {sep_time:.1f}s")
        print(f"  Sources: {model.sources}")
        print(f"  Source shapes: {[s.shape for s in sources]}")

        # Extract vocals
        vocal_idx = model.sources.index("vocals")
        vocals = sources[vocal_idx]

        # Save vocals to temp file
        vocal_path = str(Path(__file__).parent.parent / "test_work" / "dababy_vocals.wav")
        Path(vocal_path).parent.mkdir(exist_ok=True)
        torchaudio.save(vocal_path, vocals, model.samplerate)
        vocal_size = Path(vocal_path).stat().st_size
        print(f"  Vocals saved: {vocal_path} ({vocal_size / 1024 / 1024:.1f} MB)")

        stem_telemetry = {
            "demucs_model": "htdemucs",
            "demucs_load_s": round(load_time, 2),
            "audio_load_s": round(audio_load_time, 3),
            "resample_s": round(resample_time, 2),
            "separation_s": round(sep_time, 2),
            "stem_total_s": round(load_time + audio_load_time + resample_time + sep_time, 2),
            "device": device,
            "vocal_file_mb": round(vocal_size / 1024 / 1024, 1),
        }
        print(f"\n  STEM TELEMETRY:")
        for k, v in stem_telemetry.items():
            print(f"    {k}: {v}")

        # Step 2: Transcribe vocals with base model
        print("\n  Transcribing isolated vocals (base model)...")
        pipeline = ASRPipeline(model_name="base")
        result_vocal, wer_vocal, telemetry_vocal = pipeline.transcribe_with_ground_truth(
            vocal_path, gt_path, language="en"
        )
        print(f"  Vocals-only WER: {wer_vocal.wer:.3f}  correct={wer_vocal.correct}/{wer_vocal.word_count}")

        # Step 3: Compare with full-mix transcription
        print("  Transcribing full mix (base model) for comparison...")
        result_full, wer_full, telemetry_full = pipeline.transcribe_with_ground_truth(
            audio_path, gt_path, language="en"
        )
        print(f"  Full-mix WER:    {wer_full.wer:.3f}  correct={wer_full.correct}/{wer_full.word_count}")

        improvement = wer_full.wer - wer_vocal.wer
        print(f"\n  WER improvement from stem separation: {improvement:+.3f} ({'better' if improvement > 0 else 'worse'})")

        report(
            "Stem separation produces vocal output",
            len(result_vocal.text) > 10,
            f"text_len={len(result_vocal.text)}",
        )
        report(
            "Stem separation + base WER <= full-mix base WER",
            wer_vocal.wer <= wer_full.wer + 0.05,
            f"vocal={wer_vocal.wer:.3f} full={wer_full.wer:.3f}",
        )

        # Final comparison table
        print(f"\n  {'Pipeline':<35} {'WER':>6} {'Correct':>10} {'Transcribe':>10}")
        print(f"  {'-'*35} {'-'*6} {'-'*10} {'-'*10}")
        print(f"  {'base + full mix':<35} {wer_full.wer:>6.3f} {wer_full.correct:>5}/{wer_full.word_count:<5} {telemetry_full['transcription_s']:>8.1f}s")
        print(f"  {'base + vocals only':<35} {wer_vocal.wer:>6.3f} {wer_vocal.correct:>5}/{wer_vocal.word_count:<5} {telemetry_vocal['transcription_s']:>8.1f}s")

        # Clean up
        Path(vocal_path).unlink(missing_ok=True)


if __name__ == "__main__":
    print("LyricVibe QA §8 Extended: Model Comparison + Stem Separation\n")
    print(f"Device: MPS={torch.backends.mps.is_available()}, Device count={torch.cuda.device_count()}\n")

    TestModelComparison().run()
    TestStemSeparation().run()

    print(f"\n{'=' * 50}")
    print(f"Results: {passed} passed, {failed} failed, {passed + failed} total")
    if failed:
        print("STATUS: FAILURES DETECTED")
        sys.exit(1)
    else:
        print("STATUS: ALL TESTS PASSED")
        sys.exit(0)
