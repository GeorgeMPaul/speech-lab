"""
Tense of Tamil verbs, read from their endings, for written and spoken Tamil.

Stanza learned from news text, so it often misses spoken forms such as போட்டாங்க
or போறேன். The endings are regular: root, tense marker, person. This only answers
when the marker is clear, and says None for forms that can mean two things, such
as வந்தா (she came, or if she comes).
"""

import re

# Person endings that begin with a vowel sign, longest first.
_PERSON = re.compile(r"(?:னர்|ார்கள்|ீர்கள்|ாங்கள்|ீங்கள்|ாங்க|ீங்க|ேன்|ோம்|ான்|ாள்|ார்|ாரு|ாய்)$")
_QUESTION = ((re.compile(r"(ாங்க|ீங்க)ளா$"), r"\1"), (re.compile(r"ேனா$"), "ேன்"),
             (re.compile(r"ோமா$"), "ோம்"), (re.compile(r"(ார்கள|ீர்கள)ா$"), r"\1்"))

# What is left once the person is taken off; it ends in the tense marker.
_NOT = re.compile(r"மாட்ட$")  # won't: no tense of its own
_MARKERS = (
    ("Present", re.compile(r"கின்ற$")),
    ("Past", re.compile(r".(?:ந்த|த்த|ட்ட|ண்ட|ன்ற|ற்ற|ச்ச|ஞ்ச|ன்ன|ண்ண|ங்கின|ய்த|ழுத)$")),
    ("Past", re.compile(r"(?:.[ிு]|..[ோா]|போ|ஆ|யி)ன$")),
    ("Present", re.compile(r"(?:.(?<!ற்)(?<!ன்)ற|ிருக்க|இருக்க)$")),
    ("Future", re.compile(r".(?:வ|ப்ப|ட்ப|ற்ப|ண்ப|ன்ப)$")),
)

# It: ஓடுது, வந்தது, வந்துச்சு
_NEUTER = (
    ("Past", re.compile(r"..ச்சுது$")),
    ("Present", re.compile(r"(?:கிறது|கின்றது|..(?<!ழ)ுது|இருக்கு|ிருக்கு)$")),
    ("Past", re.compile(r"(?:.(?:ந்த|த்த|ட்ட|ண்ட|ன்ற|ற்ற|ஞ்ச|ச்ச|ய்த|ுத|[ிு]ன)து|(?:போன|ஆன|ான)து"
                        r"|..ுச்சு|போச்சு|ஆச்சு|யாச்சு)$")),
)
_NOT_VERBS = {"எனது", "உனது", "தனது", "என்னது", "நமது", "மாமனார்", "தகப்பனார்", "முன்னாள்"}
_NO_TENSE = {"வேணும்", "வேண்டும்", "போதும்", "கூடும்", "மட்டும்", "இன்னும்", "மீண்டும்"}


# Everyday spoken pronouns, which Stanza often takes for verbs or nouns.
PRONOUNS = set("நான் நா நாங்க நாங்கள் நாம நாம் நம்ம நீ நீங்க நீங்கள் அவன் அவ அவள் அவர் அவரு அவங்க "
               "அவர்கள் இவன் இவ இவள் இவர் இவரு இவங்க இவர்கள் அது இது அதுங்க யாரு யார் எனக்கு உனக்கு "
               "எங்களுக்கு உங்களுக்கு அவனுக்கு அவளுக்கு அவருக்கு அவங்களுக்கு என்னை என்ன உன்னை".replace("என்ன ", "").split())


def tense(word: str, is_verb: bool, last: bool = False) -> tuple[bool, str | None]:
    """(certainly a verb with a person ending, its tense or None).

    is_verb: whether something else already took it for a verb, for forms that
    look like other words. last: whether it ends the sentence, where Tamil has its verb.
    """
    word = word.strip(".,!?…\"'")
    if word in _NOT_VERBS:
        return False, None
    for pattern, back in _QUESTION:
        word = pattern.sub(back, word)
    if is_verb and word.endswith(("ின்றன", "்தன", "்டன", "்றன")):  # they (things), written
        return True, "Present" if word.endswith("ின்றன") else "Past"
    m = _PERSON.search(word)
    if m:
        base = word[:m.start()]
        if _NOT.search(base):
            return True, None
        for name, marker in _MARKERS:
            if marker.search(base):
                return True, name
        return False, None
    for name, ending in _NEUTER:
        if ending.search(word):
            # வந்தது can also be "that which came", but not at the end.
            sure = is_verb or last or name == "Present" or word.endswith("ச்சு")
            return sure, name if sure else None
    if is_verb and word.endswith("ும்") and word not in _NO_TENSE:
        return True, "Future"
    return False, None
