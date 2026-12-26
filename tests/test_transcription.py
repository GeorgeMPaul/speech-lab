"""What the app asks the speech models for. Run: python -m pytest tests"""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import indic_conformer  # noqa: E402
import marks  # noqa: E402
import media  # noqa: E402
import morphology  # noqa: E402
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


def test_marks_are_not_words():
    assert marks.without("நான் (2.4) போ::றேன் (.) sir") == "நான் போறேன் sir"
    assert marks.without("C: at 10:30 (see p. 2) s:paghetti") == "C: at 10:30 (see p. 2) spaghetti"
    assert morphology.split_utterances("C: நான் (2.4) போறேன்\nT: சரி (1.0)") == [
        {"speaker": "C", "text": "நான் போறேன்"}, {"speaker": "T", "text": "சரி"}]


@pytest.fixture
def silences(monkeypatch):
    """What the voice detector says: speech with silence at 1-3 s and 4-4.6 s."""
    import faster_whisper.vad as vad

    monkeypatch.setattr(vad, "get_speech_timestamps", lambda *_: [
        {"start": 0, "end": 16000}, {"start": 48000, "end": 64000}, {"start": 73600, "end": 96000}])


def test_silence_with_words_in_it_is_not_a_pause(silences):
    find = transcription.find_pauses
    audio = np.zeros(96000, np.float32)
    assert find(audio, words=[(0.5, "a"), (3.0, "b"), (5.0, "c")]) == [(1.0, 3.0), (4.0, 4.6)]
    assert find(audio, words=[(0.5, "a"), (2.0, "quiet"), (5.0, "c")]) == [(4.0, 4.6)]


def test_silence_where_kept_parts_were_joined_is_not_a_pause(silences):
    audio = np.zeros(96000, np.float32)
    assert transcription.find_pauses(audio, [(10, 12), (20, 24)], words=[]) == [(4.0, 4.6)]


def test_no_sound_is_skipped_around_pauses():
    audio = np.arange(96000, dtype=np.float32)
    heard = []
    pieces = list(transcription._marked_pieces(
        audio, [(0, 40000), (40000, 96000)], [(1.0, 2.0), (2.2, 2.8), (4.0, 5.0)],
        lambda clip: heard.append(clip) or "word"))
    assert np.array_equal(np.concatenate(heard), audio)
    assert " ".join(text for *_, text in pieces) == "word (1.0) word (0.6) word (1.0) word"


def test_long_pause_starts_a_line_and_every_word_is_kept(silences, monkeypatch):
    monkeypatch.setattr(indic_conformer, "speech_chunks", lambda *_: [(0, 96000)])
    model = SimpleNamespace(words=lambda _: [(0.1, "ஒரு"), (3.1, "நாள்"), (4.7, "ஆஹ்"), (5.0, "சரி")])
    lines = [e for e in transcription._conformer_ta_stream(
        np.zeros(96000, np.float32), model, None, True) if e["type"] == "segment"]
    assert [(e["start"], e["end"], e["text"]) for e in lines] == [
        (0.0, 1.0, "ஒரு"), (3.0, 6.0, "(2.0) நாள் (0.6) ஆஹ் சரி")]


@pytest.mark.parametrize("ready, chosen", [
    ({"indic-conformer-ta", "indic-transcribe"}, "indic-conformer-ta"),
    ({"indic-conformer"}, "indic-conformer"), (set(), None)])
def test_verbatim_tamil_prefers_a_model_that_keeps_informal_words(monkeypatch, ready, chosen):
    monkeypatch.setattr(transcription, "model_status", lambda: [
        {"id": m, "available": m in ready} for m in transcription.MODEL_CHOICES])
    assert transcription._verbatim_choice(None, "ta") == (chosen, "ta")
