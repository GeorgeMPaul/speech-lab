"""
Text → IPA conversion via phonemizer + espeak-ng (fully offline).

Supports English ("en") and Tamil ("ta"), with automatic detection based on
Unicode script when language is "auto".
"""

import os
import re
import sys

# On Windows, point phonemizer at the eSpeak NG DLL automatically if the
# user hasn't set PHONEMIZER_ESPEAK_LIBRARY themselves.
if sys.platform == "win32" and "PHONEMIZER_ESPEAK_LIBRARY" not in os.environ:
    for _dll in (
        r"C:\Program Files\eSpeak NG\libespeak-ng.dll",
        r"C:\Program Files (x86)\eSpeak NG\libespeak-ng.dll",
    ):
        if os.path.exists(_dll):
            os.environ["PHONEMIZER_ESPEAK_LIBRARY"] = _dll
            break

# On macOS, phonemizer sometimes can't locate the Homebrew dylib on its own.
if sys.platform == "darwin" and "PHONEMIZER_ESPEAK_LIBRARY" not in os.environ:
    for _dylib in (
        "/opt/homebrew/lib/libespeak-ng.dylib",   # Apple Silicon Homebrew
        "/usr/local/lib/libespeak-ng.dylib",      # Intel Homebrew
    ):
        if os.path.exists(_dylib):
            os.environ["PHONEMIZER_ESPEAK_LIBRARY"] = _dylib
            break

from phonemizer.backend import EspeakBackend

import marks

ESPEAK_INSTALL_HINT = (
    "eSpeak NG was not found. "
    "Windows: install it from https://github.com/espeak-ng/espeak-ng/releases "
    "(the .msi installer), then restart the app. "
    "Ubuntu/Debian: sudo apt install espeak-ng. macOS: brew install espeak-ng."
)

# espeak-ng language codes
LANG_CODES = {"en": "en-us", "ta": "ta"}

_backends: dict[str, EspeakBackend] = {}

TAMIL_RANGE = re.compile(r"[\u0B80-\u0BFF]")


def _get_backend(lang: str) -> EspeakBackend:
    if lang not in _backends:
        try:
            _backends[lang] = EspeakBackend(
                LANG_CODES[lang],
                preserve_punctuation=True,
                with_stress=(lang == "en"),  # stress marks meaningful for English
            )
        except RuntimeError as e:
            raise RuntimeError(f"{ESPEAK_INSTALL_HINT} (original error: {e})") from e
    return _backends[lang]


def detect_language(text: str) -> str:
    """Tamil if any Tamil-script characters are present, else English."""
    return "ta" if TAMIL_RANGE.search(text) else "en"


def to_ipa(text: str, language: str = "auto") -> dict:
    """
    Convert text to IPA.

    Returns:
        {
          "language": "en" | "ta",
          "ipa": full IPA string (line structure preserved),
          "words": [{"word": ..., "ipa": ...}, ...]  per-word mapping
        }
    """
    lang = detect_language(text) if language == "auto" else language
    if lang not in LANG_CODES:
        raise ValueError(f"Unsupported language: {lang}")

    backend = _get_backend(lang)
    text = marks.without(text)

    # Preserve the user's line structure: phonemize line by line.
    lines = text.splitlines() or [text]
    non_empty = [ln for ln in lines if ln.strip()]
    phonemized = backend.phonemize(non_empty, strip=True) if non_empty else []

    ipa_lines, idx = [], 0
    for ln in lines:
        if ln.strip():
            ipa_lines.append(phonemized[idx].strip())
            idx += 1
        else:
            ipa_lines.append("")
    full_ipa = "\n".join(ipa_lines)

    # Per-word mapping (useful for therapy worksheets).
    words = [w for w in re.split(r"\s+", text.strip()) if w]
    word_ipa = backend.phonemize(words, strip=True) if words else []
    pairs = [
        {"word": w, "ipa": p.strip()}
        for w, p in zip(words, word_ipa)
        if p.strip()
    ]

    return {"language": lang, "ipa": full_ipa, "words": pairs}
