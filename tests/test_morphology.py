"""Counting words and reading Tamil tense. Run: python -m pytest tests"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import marks  # noqa: E402
import morphology  # noqa: E402
import tamil_verbs  # noqa: E402

VERBS = {
    "Past": (
        "வந்தேன் வந்துட்டேன் சாப்பிட்டேன் சாப்பிட்டாங்க படிச்சேன் படிச்சான் தூங்குனேன் "
        "குடிச்சாங்க கேட்டேன் கேட்டாரு கொடுத்தாரு குடுத்தாங்க எடுத்துட்டான் விழுந்துட்டேன் "
        "விழுந்துச்சு ஓடிட்டான் நடந்தோம் பண்ணேன் பண்ணாங்க பேசுனாங்க சொன்னாரு இருந்தேன் "
        "இருந்துச்சு வலிச்சுச்சு கிடைச்சுது மறந்துட்டேன் பாத்தேன் போயிருந்தேன் வாங்குனோம் "
        "அழுதான் சிரிச்சாங்க விளையாடுனோம் நின்னேன் வச்சேன் கத்துக்கிட்டேன் போய்ட்டாங்க "
        "முடிஞ்சுடுச்சு ஆயிடுச்சு கூப்பிட்டான் எழுதுனேன் "
    ),
    "Present": (
        "வர்றேன் வந்திருக்கேன் சாப்பிடுறாங்க படிக்கிறேன் தூங்குறான் கேக்குறேன் குடுக்குறாங்க "
        "எடுக்கிறான் நடக்குறோம் பண்றேன் பேசுறாங்க சொல்றாங்க இருக்கேன் இருக்காங்க இருக்கு "
        "வலிக்குது பாக்குறேன் அழுறான் தெரியுது புரியுது நிக்கிறேன் வைக்கிறேன் கூப்பிடுறாரு "
    ),
    "Future": (
        "வருவேன் சாப்பிடுவேன் படிப்பேன் தூங்குவான் கேப்பேன் குடுப்பாங்க ஓடுவாங்க நடப்போம் "
        "பண்ணுவேன் சொல்லுவாங்க இருப்பாங்க மறந்துடுவேன் பாப்பேன் வாங்குவோம் விளையாடுவாங்க "
    ),
    None: (
        "வரமாட்டேன் போகமாட்டாங்க "
    ),
}
NOT_VERBS = (
    "அவங்க இவங்க எங்க மகன் அப்பா அண்ணன் தம்பி நாங்க நீங்க பொழுது முதுகு பேச்சு மூச்சு "
    "வயசான மருமகன் யாரு நேத்துதான் எல்லாரும் கத்திரிக்காய் தேங்காய் மாங்காய் நோய் வாய் "
    "சனியான் பெருமாள் வேலைக்காரன் வேலையாள் கடிகாரம் அஞ்சு விருந்தினர் பெற்றோர் ஆசிரியர் "
    "திருமணம் அழகான "
)


@pytest.mark.parametrize("tense", VERBS)
def test_tense_of_spoken_tamil_verbs(tense):
    for word in VERBS[tense].split():
        assert tamil_verbs.tense(word, True)[1] == tense, word


def test_other_tamil_words_are_not_taken_for_verbs():
    for word in NOT_VERBS.split():
        assert not tamil_verbs.tense(word, False)[0], word


def test_a_form_with_two_meanings_has_no_tense():
    assert tamil_verbs.tense("வந்தா", True)[1] is None        # she came, or if she comes
    assert tamil_verbs.tense("வந்தது", False) == (False, None)  # that which came
    assert tamil_verbs.tense("வந்தது", False, last=True) == (True, "Past")


@pytest.mark.parametrize("said, counted", [
    ("uh I I want to to go home", "I want to go home"),
    ("and I want and I want b- ball", "and I want ball"),
    ("ஆஹ் நான் நான் வீட்டுக்கு போறேன்", "நான் வீட்டுக்கு போறேன்"),
    ("no no no", "no"),
    ("I want what I want", "I want what I want"),
])
def test_fillers_and_repeats_are_left_out(said, counted):
    words = said.split()
    assert " ".join(w for w, why in zip(words, marks.mazes(words)) if not why) == counted


def test_text_copied_with_its_tanglish_is_counted_once():
    copied = "TAMIL\nS1: நான் போறேன்\n\nTANGLISH\nS1: naan poren\n"
    assert [u["text"] for u in morphology.split_utterances(copied)] == ["நான் போறேன்"]


def test_each_speaker_is_counted_apart(monkeypatch):
    def words(utterances):
        return [morphology._summarize_utterance(u, [
            {"word": w, "upos": "X", "pos": "other", "tense": None, "morphemes": 1}
            for w in u["text"].split()], 0) for u in utterances]
    monkeypatch.setattr(morphology, "_analyze_en", words)
    r = morphology.analyze("S1: uh I go\nS2: what did you do there\nS1: um\nS1: home")
    assert [(s["speaker"], s["summary"]["mlu_words"]) for s in r["speakers"]] == [("S1", 1.5), ("S2", 5.0)]
    assert r["speakers"][0]["summary"]["left_out"] == 2
    assert morphology.analyze("one speaker")["speakers"] == []
