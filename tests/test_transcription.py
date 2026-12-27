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
import speakers  # noqa: E402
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
def test_auto_tamil_prefers_a_model_that_keeps_informal_words(monkeypatch, ready, chosen):
    monkeypatch.setattr(transcription, "model_status", lambda: [
        {"id": m, "available": m in ready} for m in transcription.MODEL_CHOICES])
    assert {transcription._auto_choice(None, "ta", v) for v in (True, False)} == {(chosen, "ta")}


TWO_PEOPLE = [(0.0, 2.0, 1), (2.2, 4.0, 2), (4.1, 6.0, 1)]


def test_a_new_speaker_starts_a_labelled_line(silences, monkeypatch):
    monkeypatch.setattr(indic_conformer, "speech_chunks", lambda *_: [(0, 96000)])
    model = SimpleNamespace(words=lambda _: [(0.1, "ஒரு"), (3.1, "நாள்"), (4.7, "ஆஹ்"), (5.0, "சரி")])
    done = list(transcription._conformer_ta_stream(
        np.zeros(96000, np.float32), model, None, False, TWO_PEOPLE))[-1]
    assert done["text"] == "S1: ஒரு\nS2: நாள்\nS1: ஆஹ் சரி"
    assert [u["speaker"] for u in morphology.split_utterances(done["text"])] == ["S1", "S2", "S1"]


def test_whisper_lines_are_cut_where_the_speaker_changes():
    words = [(0.5, " a"), (1.0, " b"), (3.0, " c"), (5.0, " d")]
    assert [(who, [w for _, w in said]) for _, _, who, said in
            transcription._by_speaker(0, 6, words, TWO_PEOPLE)] == [
        (1, [" a", " b"]), (2, [" c"]), (1, [" d"])]


def test_speakers_are_cut_apart_without_losing_sound():
    audio, heard = np.arange(96000, dtype=np.float32), []
    pieces = list(transcription._marked_pieces(
        audio, [(0, 96000)], [(1.8, 2.4)], lambda clip: heard.append(clip) or "word", TWO_PEOPLE))
    assert np.array_equal(np.concatenate(heard), audio)
    assert [text for *_, text in pieces] == ["S1: word", "S2: (0.6) word", "S1: word"]


def test_speakers_are_numbered_as_they_first_speak(monkeypatch):
    asked = []

    def find(_audio, count):
        asked.append(count)
        return [(0, 1, 2), (1, 2, 0), (2, 3, 2)] + ([(3, 4, 5), (4, 5, 7)] if not count else [])

    monkeypatch.setattr(speakers, "_find", find)
    assert [who for *_, who in speakers.turns(None)] == [1, 2, 1]
    assert asked == [0, speakers.MOST]


def test_speech_packages_load_together():
    import onnx_asr  # noqa: F401
    import onnxruntime
    import sherpa_onnx

    assert onnxruntime.get_available_providers() and sherpa_onnx.FastClusteringConfig(num_clusters=2)


def test_lines_keep_time_order_when_the_speaker_changes_after_several_pauses(monkeypatch):
    monkeypatch.setattr(indic_conformer, "speech_chunks", lambda *_: [(0, 160000)])
    monkeypatch.setattr(transcription, "find_pauses", lambda *_: [(1.0, 3.0), (4.0, 6.0), (6.2, 6.8)])
    model = SimpleNamespace(words=lambda _: [(0.1, "ஒரு"), (7.0, "நாள்")])
    lines = [e for e in transcription._conformer_ta_stream(
        np.zeros(160000, np.float32), model, None, True, [(0.0, 1.0, 1), (6.8, 10.0, 2)])
        if e["type"] == "segment"]
    assert [(e["start"], e["end"], e["text"]) for e in lines] == [
        (0.0, 1.0, "S1: ஒரு"), (6.8, 10.0, "S2: (2.0) (2.0) (0.6) நாள்")]


@pytest.mark.parametrize("verbatim", [False, True])
def test_whisper_lines_without_word_times_are_returned(monkeypatch, verbatim):
    lines = [SimpleNamespace(start=0.0, end=1.0, text=t, words=None) for t in (" Hello there.", " ")]
    info = SimpleNamespace(language="en", language_probability=1.0, duration=1.0)
    monkeypatch.setattr(media, "load_audio", lambda *_: np.zeros(16000, np.float32))
    monkeypatch.setattr(transcription, "find_pauses", lambda *_: [])
    monkeypatch.setattr(transcription, "get_model", lambda _: SimpleNamespace(
        transcribe=lambda *_, **__: (iter(lines), info)))
    events = list(transcription.transcribe_stream("x.wav", language="en", model="large", verbatim=verbatim))
    assert [e["text"] for e in events if e["type"] == "segment"] == ["Hello there."]


def test_impossible_vowel_signs_are_removed():
    import indic_conformer_ta

    for heard, word in {"நாான்": "நான்", "எெஜென்சி": "எஜென்சி", "சிர்ேன்ச": "சிரேன்ச",
                        "ெல்லல்ல": "எல்லல்ல", "கு்ட்": "குட்", "க்்": "க்", "போறேன்": "போறேன்",
                        "கொஞ்சம்": "கொஞ்சம்", "கௌரி": "கௌரி", 
                        "அஃது": "அஃது", "்": ""}.items():
        assert indic_conformer_ta.tidy(heard) == word


def test_verbatim_english_uses_its_own_model_in_small_letters(monkeypatch):
    asked = []
    line = SimpleNamespace(start=0.0, end=1.0, text=" UH I I'M IN", words=None)
    info = SimpleNamespace(language="en", language_probability=1.0, duration=1.0)
    monkeypatch.setattr(media, "load_audio", lambda *_: np.zeros(16000, np.float32))
    monkeypatch.setattr(transcription, "find_pauses", lambda *_: [])
    monkeypatch.setattr(transcription, "model_status",
                        lambda: [{"id": "whisper-verbatim", "available": True}])
    monkeypatch.setattr(transcription, "get_model", lambda size: asked.append(size) or SimpleNamespace(
        transcribe=lambda *_, **__: (iter([line]), info)))
    events = list(transcription.transcribe_stream("x.wav", language="en", verbatim=True))
    assert asked == ["whisper-verbatim"] and events[-1]["text"] == "uh I I'm in"
    list(transcription.transcribe_stream("x.wav", language="en"))
    assert asked[-1] == transcription.resolve_model(None, "en")


@pytest.mark.parametrize("tamil_at, only_english", [(None, True), (0, False), (19, False)])
def test_auto_listens_to_the_whole_recording_for_tamil(monkeypatch, tamil_at, only_english):
    audio = np.zeros(20 * 48000, np.float32)
    if tamil_at is not None:
        audio[tamil_at * 48000:(tamil_at + 1) * 48000] = 1
    monkeypatch.setattr(indic_conformer, "speech_chunks",
                        lambda *_: [(i * 48000, (i + 1) * 48000) for i in range(20)])
    monkeypatch.setattr(transcription, "get_model", lambda _: SimpleNamespace(
        detect_language=lambda a: ("", 1.0, [("ta", 0.9), ("en", 0.1)] if a.any()
                                   else [("en", 0.9), ("ta", 0.1)])))
    assert transcription._only_english(audio) is only_english


def test_a_held_sound_is_found_and_marked_in_its_word():
    import long_sounds

    t = np.arange(16000 * 3) / 16000
    noise = np.random.default_rng(1).normal(0, 1, len(t))
    # A tone with overtones, changing every 0.1 s, but steady from 1.0 to 1.6 s.
    pitch = 120 + 40 * np.floor(t * 10) % 7
    pitch[16000:25600] = 150
    rich = sum(np.sin(2 * np.pi * np.cumsum(pitch) / 16000 * n) *
               (np.where((t > 1) & (t < 1.6), 1, np.floor(t * 10 * n) % 3) / n) for n in range(1, 12))
    audio = (0.05 * rich + 0.0005 * noise).astype(np.float32)
    found = long_sounds.find(audio)
    assert any(abs(a - 1) < 0.1 and abs(b - 1.6) < 0.1 for a, b, _ in found)
    assert not long_sounds.find(audio[:100])

    said = [(0.2, marks.Word(" we", 0.6)), (0.9, marks.Word(" soon", 1.7, 0.4)), (1.9, marks.Word(" go", 2.2))]
    marked = long_sounds.mark(said, [(1.0, 1.6, False)])
    assert [w for _, w in marked] == [" we", " soo::n", " go"] or marked[1][1] == " so::on"
    assert marks.without(" ".join(w.strip() for _, w in marked)) == "we soon go"
    assert transcription._doubtful(marked, 0.5) == [marked[1][1].strip()]


def test_a_held_tamil_sound_is_marked_after_the_whole_letter():
    import long_sounds

    word = marks.Word("போறேன்", 1.4, 0.9, [(0.1, 1), (0.2, 2), (0.9, 4), (1.2, 6)])
    assert long_sounds.mark([(0.1, word)], [(0.2, 0.8, False)])[0][1] == "போ::றேன்"
    first = marks.Word("போறேன்", 1.4, 0.9, [(0.1, 1), (0.9, 2)])  # heard the ப, not yet its ோ
    assert long_sounds.mark([(0.1, first)], [(0.1, 0.6, False)])[0][1] == "போ::றேன்"


def test_long_lines_are_divided_at_the_longest_pause_and_keep_every_word():
    words = [(float(i), marks.Word(f"w{i}", i + 0.9)) for i in range(20)]
    words[9] = (9.0, marks.Word("w9", 9.2))
    lines = list(transcription._short_lines([(0.0, 20.0, 1, words)]))
    assert [w for *_, said in lines for w in said] == words
    assert all(end - start <= transcription.LONG_LINE_S for start, end, *_ in lines)
    assert any(said[-1][1] == "w9" and end == 9.2 for _, end, _, said in lines)
    assert list(transcription._short_lines([(0, 30, None, [])])) == [(0, 30, None, [])]


def test_speech_without_a_pause_is_cut_where_it_is_quietest(monkeypatch):
    import faster_whisper.vad as vad

    audio = np.random.default_rng(1).normal(0, 0.1, 50 * 16000).astype(np.float32)
    audio[int(14.0 * 16000):int(14.1 * 16000)] = 0
    monkeypatch.setattr(vad, "get_speech_timestamps", lambda *_: [{"start": 0, "end": len(audio)}])
    pieces = indic_conformer.speech_chunks(audio, 0.2)
    assert pieces[0][0] == 0 and pieces[-1][1] == len(audio)
    assert all(a[1] == b[0] for a, b in zip(pieces, pieces[1:]))
    assert all(b - a <= 20 * 16000 for a, b in pieces) and 14.0 <= pieces[0][1] / 16000 <= 14.1


def test_a_word_that_whisper_gives_in_two_parts_stays_whole():
    found = [SimpleNamespace(word=w, start=a, end=b, probability=p) for w, a, b, p in
             [(" I", 0, 0.2, 0.9), (" DON", 0.3, 0.5, 0.9), ("'T", 0.5, 0.6, 0.4)]]
    words = transcription._whole_words(found, str.lower)
    assert [(at, str(w), w.end, w.sure) for at, w in words] == [(0, " i", 0.2, 0.9), (0.3, " don't", 0.6, 0.4)]
