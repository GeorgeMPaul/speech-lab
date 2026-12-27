"""
Finds sounds that are held for longer than usual, such as the o in "sooo" or a
drawn-out s, from the sound itself. No model is involved.

A sound counts as held when it stays loud, and its tone hardly changes, for
a set time. Tried on 3-second English clips of people who stutter, labelled by
listeners (FluencyBank and SEP-28k): at 0.4 seconds it found something in 41% of the
289 clips where all three listeners heard a held sound, and in 3% of 1,300 clips
without a stutter. Short or shaky holds are what it misses. Ordinary Tamil has longer
vowels, so there the time is 0.5 seconds. That still marks about 3 sounds a minute.
"""

import re

import numpy as np

import marks

RATE = 16000
HOP = 160          # 10 ms
WINDOW = 512
LEAST_S = 0.4
LEAST_TAMIL_S = 0.5
TONE_CHANGE = 4.0  # dB, the most that a held sound may differ from its own average

_FREQS = np.fft.rfftfreq(1024, 1 / RATE)
_HANN = np.hanning(WINDOW).astype(np.float32)


def _bands(count: int = 24) -> np.ndarray:
    mel = np.linspace(2595 * np.log10(1 + 100 / 700), 2595 * np.log10(1 + 6000 / 700), count + 2)
    edges = 700 * (10 ** (mel / 2595) - 1)
    return np.stack([np.interp(_FREQS, edges[i:i + 3], [0, 1, 0]) for i in range(count)])


_BANDS = _bands()
_PITCH = slice(40, 267)  # 60 to 400 Hz
_TAPER = np.fft.irfft(np.abs(np.fft.rfft(_HANN, 1024)) ** 2)


def find(audio: np.ndarray, least: float = LEAST_S) -> list[tuple[float, float, bool]]:
    """(start, end, whether it is a hiss) in seconds, for each held sound in a short clip."""
    if len(audio) < WINDOW:
        return []
    padded = np.pad(audio.astype(np.float32), WINDOW // 2)
    frames = np.lib.stride_tricks.sliding_window_view(padded, WINDOW)[::HOP] * _HANN
    power = np.abs(np.fft.rfft(frames, 1024)) ** 2
    loud = 10 * np.log10((frames ** 2).mean(1) + 1e-14)
    total = power.sum(1) + 1e-9
    echo = np.fft.irfft(power)
    pitch = echo[:, _PITCH] / (_TAPER[_PITCH] / _TAPER[0])
    voiced = pitch.max(1) > 0.6 * echo[:, 0] + 1e-9
    hiss = power[:, _FREQS > 2500].sum(1) / total > 0.6
    speech = np.percentile(loud, 95)
    held = ((loud > speech - 30) & voiced) | ((loud > speech - 20) & hiss)

    tone = 20 * np.log10(np.sqrt(power) @ _BANDS.T + 1e-6)
    tone -= tone.mean(1, keepdims=True)
    sums = np.cumsum(np.pad(tone, ((3, 2), (0, 0)), "edge"), axis=0)
    tone = (sums[5:] - sums[:-5]) / 5  # over 50 ms

    out, i = [], 0
    while i < len(held):
        j, mean, count = i, tone[i].copy(), 1
        while held[i] and j + 1 < len(held) and held[j + 1] and \
                np.sqrt(((tone[j + 1] - mean) ** 2).mean()) < TONE_CHANGE:
            j += 1
            count += 1
            mean += (tone[j] - mean) / min(count, 20)
        if (j - i) * HOP / RATE >= least:
            out.append((i * HOP / RATE, j * HOP / RATE, bool(hiss[i:j + 1].mean() > 0.5)))
            i = j
        i += 1
    return out


_VOWEL = re.compile("[aeiouy]", re.I)
_HISS = re.compile("[sfzcxvh]", re.I)
_SIGN = re.compile("[\u0bbe-\u0bcd\u0bd7]")  # belongs to the letter before it


def mark(words: list, sounds: list[tuple[float, float, bool]]) -> list:
    """The (seconds, word) pairs, with :: after the letter that each sound was heard in."""
    words = list(words)
    for start, end, hiss in reversed(sounds):
        # The word that takes up most of the sound.
        shared = [min(end, getattr(w, "end", at + 0.3)) - max(start, at) for at, w in words]
        if not shared or max(shared) < min(0.1, (end - start) / 3):
            continue
        n = int(np.argmax(shared))
        at, word = words[n]
        place = _place(word, at, (start + end) / 2, hiss)
        if place and "::" not in word:
            words[n] = (at, marks.Word(word[:place] + "::" + word[place:],
                                       getattr(word, "end", at + 0.3), getattr(word, "sure", None)))
    return words


def _place(word, at: float, middle: float, hiss: bool) -> int:
    """After which letter of the word the sound was held. 0 if the word has no letters."""
    letters = [i for i, c in enumerate(word) if c.isalpha()]
    if not letters:
        return 0
    if getattr(word, "places", ()):  # when each part of the word was heard
        place = max([i for heard, i in word.places if heard <= middle] or [word.places[0][1]])
    else:
        share = (middle - at) / max(getattr(word, "end", at + 0.3) - at, 0.01)
        guess = letters[min(len(letters) - 1, max(0, int(share * len(letters))))]
        fits = [i for i in letters if (_HISS if hiss else _VOWEL).match(word[i])] or letters
        place = min(fits, key=lambda i: abs(i - guess)) + 1
    while place < len(word) and _SIGN.match(word[place]):
        place += 1
    return place
