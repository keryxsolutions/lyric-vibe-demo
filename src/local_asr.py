"""
LyricVibe Local ASR Pipeline Module
Transcribes audio files using OpenAI Whisper and computes WER against ground truth.

Supports:
- Direct ASR transcription
- Stem separation fallback (placeholder for Demucs integration)
- WER computation against ground truth lyrics
- Runtime and memory profiling
- Multi-model comparison (tiny, base, small, medium, turbo)
"""

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import whisper
import torch
from whisper import Whisper


@dataclass
class TranscriptionResult:
    path: str
    text: str
    language: str
    duration: float
    runtime_seconds: float
    model_name: str
    model_load_seconds: float = 0.0
    segments: list[dict] = field(default_factory=list)
    telemetry: dict = field(default_factory=dict)

    @property
    def real_time_factor(self) -> float:
        return self.runtime_seconds / self.duration if self.duration > 0 else 0.0


@dataclass
class WERResult:
    reference: str
    hypothesis: str
    wer: float
    word_count: int
    substitutions: int
    deletions: int
    insertions: int
    correct: int


def normalize_text(text: str) -> str:
    text = text.lower()
    text = re.sub(r"\[.*?\]", "", text)
    text = re.sub(r"\(.*?\)", "", text)
    text = re.sub(r"[^a-z0-9\s']", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def compute_wer(reference: str, hypothesis: str) -> WERResult:
    ref_words = normalize_text(reference).split()
    hyp_words = normalize_text(hypothesis).split()

    n = len(ref_words)
    m = len(hyp_words)

    if n == 0:
        return WERResult(reference, hypothesis, 0.0 if m == 0 else 1.0, 0, 0, 0, m, 0)

    d = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        d[i][0] = i
    for j in range(m + 1):
        d[0][j] = j

    for i in range(1, n + 1):
        for j in range(1, m + 1):
            cost = 0 if ref_words[i - 1] == hyp_words[j - 1] else 1
            d[i][j] = min(
                d[i - 1][j] + 1,
                d[i][j - 1] + 1,
                d[i - 1][j - 1] + cost,
            )

    i, j = n, m
    subs = ins = dels = 0
    while i > 0 or j > 0:
        if i > 0 and j > 0 and ref_words[i - 1] == hyp_words[j - 1]:
            i -= 1
            j -= 1
        elif i > 0 and j > 0 and d[i][j] == d[i - 1][j - 1] + 1:
            subs += 1
            i -= 1
            j -= 1
        elif j > 0 and d[i][j] == d[i][j - 1] + 1:
            ins += 1
            j -= 1
        else:
            dels += 1
            i -= 1

    errors = subs + dels + ins
    wer = errors / n if n > 0 else 0.0
    correct = n - subs - dels

    return WERResult(
        reference=reference,
        hypothesis=hypothesis,
        wer=wer,
        word_count=n,
        substitutions=subs,
        deletions=dels,
        insertions=ins,
        correct=correct,
    )


class ASRPipeline:
    def __init__(self, model_name: str = "base"):
        self.model_name = model_name
        self._model: Optional[Whisper] = None
        self._model_load_seconds: float = 0.0

    def load_model(self) -> float:
        if self._model is None:
            start = time.time()
            self._model = whisper.load_model(self.model_name)
            device = "mps" if torch.backends.mps.is_available() else "cpu"
            if device == "mps":
                self._model = self._model.to(device)
            self._model_load_seconds = time.time() - start
        return self._model_load_seconds

    def transcribe(self, path: str, language: Optional[str] = None) -> TranscriptionResult:
        load_time = self.load_model()
        audio = whisper.load_audio(path)
        duration = len(audio) / whisper.audio.SAMPLE_RATE

        start = time.time()
        options = {}
        if language:
            options["language"] = language
        result = self._model.transcribe(path, **options)
        elapsed = time.time() - start

        segments = []
        total_logprob = 0.0
        total_no_speech = 0.0
        for seg in result.get("segments", []):
            total_logprob += seg.get("avg_logprob", 0)
            total_no_speech += seg.get("no_speech_prob", 0)
            segments.append({
                "start": seg["start"],
                "end": seg["end"],
                "text": seg["text"],
                "avg_logprob": seg.get("avg_logprob", 0),
                "no_speech_prob": seg.get("no_speech_prob", 0),
            })

        n_segs = len(segments) if segments else 1
        telemetry = {
            "model": self.model_name,
            "audio_path": Path(path).name,
            "audio_duration_s": round(duration, 2),
            "model_load_s": round(load_time, 3),
            "transcription_s": round(elapsed, 3),
            "total_s": round(load_time + elapsed, 3),
            "rtf": round(elapsed / duration, 4) if duration > 0 else 0,
            "segment_count": len(segments),
            "avg_logprob": round(total_logprob / n_segs, 4),
            "avg_no_speech_prob": round(total_no_speech / n_segs, 4),
            "text_length": len(result["text"]),
            "language": result["language"],
        }

        return TranscriptionResult(
            path=path,
            text=result["text"],
            language=result["language"],
            duration=duration,
            runtime_seconds=elapsed,
            model_name=self.model_name,
            model_load_seconds=load_time,
            segments=segments,
            telemetry=telemetry,
        )

    def transcribe_with_ground_truth(
        self, path: str, ground_truth_path: str, language: Optional[str] = None
    ) -> tuple[TranscriptionResult, WERResult, dict]:
        transcription = self.transcribe(path, language=language)
        gt_load_start = time.time()
        with open(ground_truth_path) as f:
            gt = json.load(f)
        gt_load_time = time.time() - gt_load_start
        wer_start = time.time()
        wer_result = compute_wer(gt["lyrics"], transcription.text)
        wer_time = time.time() - wer_start
        full_telemetry = {
            **transcription.telemetry,
            "ground_truth_load_s": round(gt_load_time, 4),
            "wer_compute_s": round(wer_time, 4),
            "ground_truth_chars": gt.get("char_count", 0),
            "ground_truth_lines": gt.get("line_count", 0),
            "wer": round(wer_result.wer, 4),
            "wer_correct": wer_result.correct,
            "wer_total": wer_result.word_count,
            "wer_substitutions": wer_result.substitutions,
            "wer_deletions": wer_result.deletions,
            "wer_insertions": wer_result.insertions,
        }
        return transcription, wer_result, full_telemetry


def load_ground_truth(name: str) -> Optional[dict]:
    gt_path = Path(__file__).parent.parent / "test_data" / "ground_truth" / f"{name}.json"
    if gt_path.exists():
        with open(gt_path) as f:
            return json.load(f)
    return None
