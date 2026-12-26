"""
IndicConformer, the smaller Tamil-only version (AI4Bharat, MIT licence), run
locally with ONNX from backend/models/indic-conformer-ta.

It writes what it hears: it keeps informal Tamil and most repeats and "ah"
sounds. In exchange its spelling is rougher, above all for English words, which
come out in Tamil letters. It also gives the time of each word, so pauses can be
put in the right place. It has no way to accept key terms.
"""

import re
import unicodedata
from pathlib import Path

import numpy as np

MODEL_DIR = Path(__file__).resolve().parent / "models" / "indic-conformer-ta"
FILES = ("config.json", "vocab.txt", "model.onnx", "model.onnx_data")
SAMPLE_RATE = 16000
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
        """(seconds from the start of this clip, word) for one mono 16 kHz clip."""
        heard = self._asr.recognize(wav, sample_rate=SAMPLE_RATE)
        out: list[tuple[float, str]] = []
        for token, at in zip(heard.tokens or [], heard.timestamps or []):
            if token.startswith(" ") or not out:
                out.append((float(at), token.strip()))
            else:
                out[-1] = (out[-1][0], out[-1][1] + token)
        return [(at, word) for at, word in ((at, tidy(w)) for at, w in out) if word]
