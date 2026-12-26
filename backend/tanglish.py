"""
Tamil script -> readable phonetic Latin ("Tanglish").

Goal: how-you'd-text-it spelling that a Tamil speaker recognises at a glance:
    வணக்கம்            -> vanakkam
    தமிழ்              -> thamizh
    எப்படி இருக்கீங்க  -> eppadi irukkeengka
    கோபம்             -> kobam
    என் பெயர் லின்சி   -> en peyar linsi

Self-contained, offline, rule-based (no external dependency). It walks the
Tamil abugida directly:

  * each consonant carries an inherent "a" unless a vowel sign or the pulli
    (virama, U+0BCD) follows;
  * single stop consonants between vowels are voiced (க->g, ட->d, த->dh,
    ப->b) -- how Tamil is actually pronounced and written in Tanglish --
    while doubled stops (க்க -> kk) and word-initial stops stay unvoiced;
  * long vowels are doubled where readers expect it (ஆ->aa, ஈ->ee, ஊ->oo).
"""

import re

TAMIL_RANGE = re.compile(r"[஀-௿]")

PULLI = "்"   # virama
AYTHAM = "ஃ"  # aytham

VOWELS_INDEP = {
    "அ": "a", "ஆ": "aa", "இ": "i", "ஈ": "ee", "உ": "u", "ஊ": "oo",
    "எ": "e", "ஏ": "e", "ஐ": "ai", "ஒ": "o", "ஓ": "o", "ஔ": "au",
}

VOWEL_SIGNS = {
    "ா": "aa", "ி": "i", "ீ": "ee", "ு": "u", "ூ": "oo",
    "ெ": "e", "ே": "e", "ை": "ai", "ொ": "o", "ோ": "o", "ௌ": "au",
}

# consonant -> (base, voiced). voiced used only for a single stop between vowels.
CONSONANTS = {
    "க": ("k", "g"), "ங": ("ng", "ng"), "ச": ("s", "s"), "ஜ": ("j", "j"),
    "ஞ": ("nj", "nj"), "ட": ("t", "d"), "ண": ("n", "n"), "த": ("th", "dh"),
    "ந": ("n", "n"), "ன": ("n", "n"), "ப": ("p", "b"), "ம": ("m", "m"),
    "ய": ("y", "y"), "ர": ("r", "r"), "ற": ("r", "r"), "ல": ("l", "l"),
    "ள": ("l", "l"), "ழ": ("zh", "zh"), "வ": ("v", "v"), "ஶ": ("sh", "sh"),
    "ஷ": ("sh", "sh"), "ஸ": ("s", "s"), "ஹ": ("h", "h"),
}


def has_tamil(text: str) -> bool:
    return bool(TAMIL_RANGE.search(text or ""))


def to_tanglish(text: str) -> str:
    """Romanize Tamil text to readable phonetic Latin. Non-Tamil characters
    (spaces, Latin words, punctuation) pass through unchanged."""
    if not text or not has_tamil(text):
        return text or ""

    out = []
    prev_vowel_ending = False
    i, n = 0, len(text)

    while i < n:
        ch = text[i]

        if ch in VOWELS_INDEP:
            out.append(VOWELS_INDEP[ch])
            prev_vowel_ending = True
            i += 1
            continue

        if ch in CONSONANTS:
            base, voiced = CONSONANTS[ch]
            nxt = text[i + 1] if i + 1 < n else ""

            if nxt == PULLI:
                out.append(base)
                prev_vowel_ending = False
                i += 2
                continue

            cons = voiced if (prev_vowel_ending and voiced != base) else base

            if nxt in VOWEL_SIGNS:
                out.append(cons + VOWEL_SIGNS[nxt])
                i += 2
            else:
                out.append(cons + "a")
                i += 1
            prev_vowel_ending = True
            continue

        if ch == AYTHAM:
            out.append("h")
            prev_vowel_ending = False
            i += 1
            continue

        out.append(ch)
        prev_vowel_ending = False
        i += 1

    return "".join(out)
