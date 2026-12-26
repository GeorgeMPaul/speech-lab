"""
ThamizhiMorph wrapper — Tamil morphological analysis via Foma FSTs.

ThamizhiMorph (Sarveswaran, Dias & Butt, 2021) is an open-source FST-based
morphological analyser for Tamil: https://github.com/sarves/thamizhi-morph

This wrapper:
  * finds the `flookup` binary (from Foma, https://fomafst.github.io/) on
    PATH, or via the THAMIZHI_FLOOKUP environment variable;
  * on first use, downloads the ThamizhiMorph FST model files from GitHub
    into backend/models/thamizhi/fsts/ (one-time, ~a few MB);
  * batch-looks-up words against each FST (lexicon FSTs first, guesser
    FSTs as fallback) and parses the `lemma+pos+tag+tag...` output.

If Foma isn't installed, a RuntimeError with setup instructions is raised —
the API surfaces it to the UI so the user can either install Foma or switch
the Tamil engine to Stanza.
"""

import io
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path

REPO_ZIP_URL = "https://github.com/sarves/thamizhi-morph/archive/refs/heads/master.zip"

MODELS_DIR = Path(__file__).resolve().parent / "models" / "thamizhi"
FSTS_DIR = MODELS_DIR / "fsts"

FOMA_INSTALL_HINT = (
    "ThamizhiMorph needs the Foma tool ('flookup'). "
    "Windows: download the Foma binaries from https://fomafst.github.io/ "
    "(or https://github.com/mhulden/foma/releases), unzip, and either add the "
    "folder to PATH or set THAMIZHI_FLOOKUP to the full path of flookup.exe. "
    "Ubuntu/Debian: sudo apt install foma-bin. macOS: brew install foma. "
    "Alternatively, switch the Tamil engine to Stanza (no extra install)."
)

_lock = threading.Lock()
_flookup_path: str | None = None


def _find_flookup() -> str:
    env = os.environ.get("THAMIZHI_FLOOKUP")
    if env and Path(env).exists():
        return env
    found = shutil.which("flookup")
    if found:
        return found
    # Common Windows locations
    if sys.platform == "win32":
        for cand in (
            r"C:\Program Files\foma\flookup.exe",
            r"C:\Program Files (x86)\foma\flookup.exe",
            r"C:\foma\flookup.exe",
        ):
            if Path(cand).exists():
                return cand
    raise RuntimeError(FOMA_INSTALL_HINT)


def _download_fsts() -> None:
    """One-time download of the FST model files from the GitHub repo."""
    FSTS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(REPO_ZIP_URL, timeout=120) as resp:
            data = resp.read()
    except Exception as e:
        raise RuntimeError(
            "Could not download the ThamizhiMorph FST models from GitHub "
            f"({REPO_ZIP_URL}). Check the internet connection and try again, "
            f"or switch the Tamil engine to Stanza. (original error: {e})"
        ) from e
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for name in zf.namelist():
            # e.g. thamizhi-morph-master/FST-Models/tamil-nouns.fst
            if "/FST-Models/" not in name or name.endswith("/"):
                continue
            target = FSTS_DIR / Path(name).name
            with zf.open(name) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
    if not list(FSTS_DIR.glob("*.fst")):
        raise RuntimeError(
            "The ThamizhiMorph download finished but no .fst files were found. "
            "The repository layout may have changed — please report this."
        )


def _fst_order() -> tuple[list[Path], list[Path]]:
    """Return (lexicon FSTs, guesser FSTs), honouring fst-list files if present."""
    def listed(fname: str) -> list[Path]:
        f = FSTS_DIR / fname
        out = []
        if f.exists():
            for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
                p = FSTS_DIR / line.strip()
                if line.strip() and p.exists():
                    out.append(p)
        return out

    mains = listed("fst-list")
    guessers = listed("guesser-list")
    if not mains:
        all_fsts = sorted(FSTS_DIR.glob("*.fst"))
        guessers = [p for p in all_fsts if "guess" in p.name.lower()]
        mains = [p for p in all_fsts if "guess" not in p.name.lower()]
    return mains, guessers


def ensure_ready() -> str:
    """Ensure flookup + FST models are available. Returns flookup path."""
    global _flookup_path
    with _lock:
        if _flookup_path is None:
            path = _find_flookup()
            if not list(FSTS_DIR.glob("*.fst")):
                _download_fsts()
            _flookup_path = path
    return _flookup_path


def is_available() -> dict:
    """Non-throwing status check for /api/health."""
    try:
        flookup = _find_flookup()
    except RuntimeError as e:
        return {"ok": False, "reason": str(e)}
    have_fsts = bool(list(FSTS_DIR.glob("*.fst"))) if FSTS_DIR.exists() else False
    return {
        "ok": True,
        "flookup": flookup,
        "fsts_downloaded": have_fsts,
    }


def _run_flookup(flookup: str, fst: Path, words: list[str]) -> dict[str, list[str]]:
    """Look up many words against one FST. Returns word -> [analysis, ...]."""
    if not words:
        return {}
    proc = subprocess.run(
        [flookup, str(fst)],
        input="\n".join(words) + "\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    results: dict[str, list[str]] = {}
    for line in proc.stdout.splitlines():
        if "\t" not in line:
            continue
        surface, analysis = line.split("\t", 1)
        surface, analysis = surface.strip(), analysis.strip()
        if not analysis or analysis == "+?" or analysis.endswith("+?"):
            continue
        results.setdefault(surface, []).append(analysis)
    return results


TENSE_PATTERNS = [
    ("Past", re.compile(r"\bpast\b|(?<![a-z])past(?![a-z])", re.I)),
    ("Present", re.compile(r"pres", re.I)),
    ("Future", re.compile(r"fut", re.I)),
]


def parse_analysis(analysis: str) -> dict:
    """Parse 'lemma+pos+tag+tag...' into structured info.

    Example outputs from ThamizhiMorph:
        தமிழ்+noun+nom
        வா+verb+fin-sim-past+3sm
    """
    parts = [p for p in analysis.split("+") if p]
    lemma = parts[0] if parts else analysis
    pos_raw = parts[1].lower() if len(parts) > 1 else ""
    tags = parts[2:]
    tag_str = "+".join(tags)

    if "noun" in pos_raw or pos_raw in ("pronoun", "propn"):
        pos = "pronoun" if "pron" in pos_raw else "noun"
    elif "verb" in pos_raw or pos_raw in ("aux",):
        pos = "verb"
    elif "adj" in pos_raw:
        pos = "adjective"
    elif "adv" in pos_raw:
        pos = "adverb"
    else:
        pos = pos_raw or "other"

    tense = None
    if pos == "verb":
        low = tag_str.lower()
        if "past" in low:
            tense = "Past"
        elif "pres" in low:
            tense = "Present"
        elif "fut" in low:
            tense = "Future"

    # Morpheme count approximation: lemma + each morphological tag component.
    morphemes = 1 + sum(len([t for t in tag.split("-") if t]) for tag in tags)

    return {
        "lemma": lemma,
        "pos": pos,
        "pos_raw": pos_raw,
        "tags": tags,
        "tense": tense,
        "morphemes": morphemes,
        "analysis": analysis,
    }


def analyze_words(words: list[str]) -> dict[str, dict]:
    """Analyse unique Tamil words. Returns word -> parsed analysis info.

    Words that no FST recognises map to {"pos": "unknown", ...}.
    """
    flookup = ensure_ready()
    unique = list(dict.fromkeys(w for w in words if w))
    mains, guessers = _fst_order()

    resolved: dict[str, dict] = {}
    remaining = list(unique)

    for group in (mains, guessers):
        for fst in group:
            if not remaining:
                break
            found = _run_flookup(flookup, fst, remaining)
            for word, analyses in found.items():
                parsed = parse_analysis(analyses[0])
                parsed["all_analyses"] = analyses[:5]
                resolved[word] = parsed
            remaining = [w for w in remaining if w not in resolved]

    for w in remaining:
        resolved[w] = {
            "lemma": w,
            "pos": "unknown",
            "pos_raw": "",
            "tags": [],
            "tense": None,
            "morphemes": None,
            "analysis": None,
            "all_analyses": [],
        }
    return resolved
