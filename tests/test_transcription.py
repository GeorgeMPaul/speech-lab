"""What the app asks the speech models for. Run: python -m pytest tests"""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import media  # noqa: E402
import transcription  # noqa: E402


@pytest.mark.parametrize("language", ["ta", "en", "mix", None])
def test_whisper_is_not_given_a_sentence_it_could_return_as_speech(monkeypatch, language):
    asked = {}

    def transcribe(_audio, **options):
        asked.update(options)
        return iter(()), SimpleNamespace(language="ta", language_probability=1.0, duration=1.0)

    monkeypatch.setattr(media, "load_audio", lambda *_: np.zeros(16000, np.float32))
    monkeypatch.setattr(transcription, "get_model",
                        lambda _: SimpleNamespace(transcribe=transcribe))
    list(transcription.transcribe_stream("x.wav", language=language, model="large"))
    assert asked["language"] == (language if language in ("ta", "en") else None)
    assert not asked.get("initial_prompt") and not asked.get("hotwords")
