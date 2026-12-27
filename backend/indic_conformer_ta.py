"""
IndicConformer, the smaller Tamil-only version (AI4Bharat, MIT licence), run
locally with ONNX from backend/models/indic-conformer-ta.

It writes what it hears: it keeps informal Tamil and most repeats and "ah"
sounds. In exchange its spelling is rougher, above all for English words, which
come out in Tamil letters. It also gives the time of each word, so pauses can be
put in the right place. It has no way to accept key terms.
"""

import math
import re
import unicodedata
from pathlib import Path

import numpy as np

import marks

MODEL_DIR = Path(__file__).resolve().parent / "models" / "indic-conformer-ta"
FILES = ("config.json", "vocab.txt", "model.onnx", "model.onnx_data")
SAMPLE_RATE = 16000
LAST_PART_S = 0.15  # the model says when each part of a word is heard, not when it ends
# The model sometimes writes vowel signs where Tamil has none, which show up as
# dotted circles: after another sign (நாான், கு்ட்), a full vowel (எெ) or a dot (ர்ே).
AFTER_SIGN = re.compile(r"([\u0bbe-\u0bcd])[\u0bbe-\u0bcd]+")
AFTER_VOWEL = re.compile(r"([\u0b85-\u0b94])[\u0bbe-\u0bcd]+")
AFTER_DOT = re.compile(r"\u0bcd+(?=[\u0bbe-\u0bcc])")
VOWEL_OF = dict(zip("ாிீுூெேைொோௌ", "ஆஇஈஉஊஎஏஐஒஓஔ"))


def tidy(word: str) -> str:
    """The word without vowel signs in places where no Tamil word has them."""
    word = unicodedata.normalize("NFC", word).lstrip("\u0bcd")
    word = VOWEL_OF.get(word[:1], word[:1]) + word[1:]
    return AFTER_SIGN.sub(r"\1", AFTER_DOT.sub("", AFTER_VOWEL.sub(r"\1", word)))


def is_downloaded() -> bool:
    return all((MODEL_DIR / f).is_file() for f in FILES)


class IndicConformerTamil:
    def __init__(self):
        if not is_downloaded():
            raise RuntimeError("IndicConformer Tamil is not downloaded.")
        import onnx_asr

        # A folder on this computer is only read, never looked up online.
        self._asr = onnx_asr.load_model(
            "nemo-conformer-ctc", str(MODEL_DIR),
            providers=["CPUExecutionProvider"]).with_timestamps()

    def words(self, wav: np.ndarray) -> list[tuple[float, str]]:
        """(seconds from the start of this clip, marks.Word) for one mono 16 kHz clip.
        A word is as sure as the part of it that the model was least sure of."""
        heard = self._asr.recognize(wav, sample_rate=SAMPLE_RATE)
        words: list[list[tuple[float, str, float]]] = []
        for token, at, odds in zip(heard.tokens or [], heard.timestamps or [], heard.logprobs or []):
            if token.startswith(" ") or not words:
                words.append([])
            words[-1].append((float(at), token.strip(), float(odds)))
        out = []
        for parts in words:
            text, places = "", []
            for at, token, _ in parts:
                text += token
                places.append((at, len(tidy(text))))
            if tidy(text):
                out.append((parts[0][0], marks.Word(
                    tidy(text), parts[-1][0] + LAST_PART_S, math.exp(min(p[2] for p in parts)), places)))
        return out
