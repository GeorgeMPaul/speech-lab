"""
Indic-Transcribe-core (Bodhan AI / AI4Bharat, Indic Open Model License v1.0).

Runs from backend/models/indic-transcribe-core on this machine. The model needs
the Python files that ship with it; those were read before use and make no
network calls. The download is pinned to one revision, so they can't change
without someone downloading the model again.

It writes each language in its own script, so English words inside Tamil speech
come out in Tamil letters. It has no way to accept key terms.
"""

import os
import sys
from pathlib import Path

from indic_conformer import speech_chunks

MODEL_DIR = Path(__file__).resolve().parent / "models" / "indic-transcribe-core"
SAMPLE_RATE = 16000
LANGS = ("ta", "en")
MAX_PIECE_S = 30.0   # the longest clip the model was trained on


def is_downloaded() -> bool:
    return all((MODEL_DIR / f).is_file() for f in (
        "model.safetensors", "config.json", "indic_transcribe.py", "long_form.py",
        "feature_extractor.safetensors", "tokenizer_multilingual.model"))


class IndicTranscribeLocal:
    def __init__(self):
        if not is_downloaded():
            raise RuntimeError("Indic-Transcribe is not downloaded.")
        if str(MODEL_DIR) not in sys.path:
            sys.path.append(str(MODEL_DIR))
        import long_form
        from indic_transcribe import IndicTranscribe

        self._long = long_form
        self._asr = IndicTranscribe.from_pretrained(
            str(MODEL_DIR), device=os.environ.get("INDIC_TRANSCRIBE_DEVICE", "cpu"))

    def identify(self, audio) -> tuple[str, float]:
        """Tamil or English, judged from up to three 20-second windows."""
        window, total = 20 * SAMPLE_RATE, len(audio)
        starts = [0] if total <= window else [
            int((total - window) * f) for f in (0.25, 0.5, 0.75)]
        score = dict.fromkeys(LANGS, 0.0)
        for s in starts:
            for lang, p in self._asr.identify(audio[s:s + window], allowed_langs=LANGS):
                score[lang] += p
        best = max(score, key=score.get)
        return best, score[best] / (sum(score.values()) or 1)

    def pieces(self, audio, lang: str, vad_threshold: float):
        """Yield (start, end, text), cutting at pauses into <= 30 s pieces.

        Pauses come from the app's voice detector. The splitter that ships with
        the model looks for near-silence, which noisy recordings never reach,
        so it cut at exactly 30 s, often mid-word.
        """
        for a, b in speech_chunks(audio, vad_threshold, MAX_PIECE_S):
            if b - a < SAMPLE_RATE // 10:
                continue
            yield a, b, self.transcribe(audio[a:b], lang)

    def transcribe(self, clip, lang: str) -> str:
        """One clip of up to MAX_PIECE_S seconds."""
        import torch

        return self._long._decode_guarded(
            self._asr, torch.as_tensor(clip).float(), lang, "native",
            {"max_new_tokens": self._long.CHUNK_MAX_NEW_TOKENS}).strip()
