"""
Marks in a verbatim transcript that show how something was said.

They follow CHAT, the TalkBank system: (2.4) is a pause of 2.4 seconds, (.) a
short pause, and a colon after a sound means it was held: போ::றேன். They are not
words, so they are taken out before words are counted or turned into IPA.
"""

import re

_PAUSE = re.compile(r"\((?:\d+(?:\.\d+)?|\.{1,3}|…)\)")
_LETTER = r"[^\W\d_஀-௿]|[\u0b80-\u0be5]"
_HELD = re.compile(rf"(?<={_LETTER}):+(?={_LETTER})|(?<={_LETTER}):{{2,}}")


def pause(seconds: float) -> str:
    return f"({seconds:.1f})"


def transcript(text: str) -> str:
    """The transcript alone, from text copied or downloaded with its Tanglish version."""
    m = re.match(r"\s*TAMIL\n(.*?)\n\s*TANGLISH\n", text, re.S)
    return m[1] if m else text


_FILLERS = set("uh uhh uhm um umm er erm ah ahh eh hm hmm mm mmm mhm "
               "ஆ ஆஹ் ஆஹ அஹ் அ ம் ம்ம் உம் ம்ஹ்ம் ஹ்ம் ஹ்ம்ம் ஏஹ் எஹ்".split())
_EDGES = " .,!?…;:\"'“”‘’"


def mazes(words: list[str]) -> list[str | None]:
    """For each word: "filler", "broken off", "repeat", or None for a word that counts.
    SALT leaves these out of its counts. Of a repeated word or phrase the last one counts."""
    plain = [w.strip(_EDGES).lower() for w in words]
    out: list[str | None] = [
        "filler" if w in _FILLERS else "broken off" if len(w) > 1 and w[-1] in "-–—" else None
        for w in plain]
    kept = [i for i, why in enumerate(out) if why is None and plain[i]]
    i = 0
    while i < len(kept):
        for size in (4, 3, 2, 1):  # the longest repeated phrase first
            first, again = kept[i:i + size], kept[i + size:i + 2 * size]
            if len(again) == size and [plain[n] for n in first] == [plain[n] for n in again]:
                for n in first:
                    out[n] = "repeat"
                i += size
                break
        else:
            i += 1
    return out


def without(text: str) -> str:
    """The words alone. Line breaks stay."""
    text = _HELD.sub("", _PAUSE.sub(" ", text))
    return re.sub(r"[^\S\n]+", " ", text)
