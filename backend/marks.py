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


def without(text: str) -> str:
    """The words alone. Line breaks stay."""
    text = _HELD.sub("", _PAUSE.sub(" ", text))
    return re.sub(r"[^\S\n]+", " ", text)
