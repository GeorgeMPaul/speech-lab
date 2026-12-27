"""
Speech Elf — OCR engine (fully offline).

Handles both *digital* documents (PDFs that already carry a real text layer)
and *scanned* ones (page images, photos, faxes), and every mixture of the two.

Pipeline
--------
    1. Load        PDF via PyMuPDF, or a plain image via Pillow.
    2. Classify    per page: does it already have an extractable text layer?
    3. Extract     digital pages -> read the embedded text (perfect, instant).
                   scanned pages -> render at the chosen DPI, preprocess, OCR.
    4. Report      full text plus every scrap of OCR information: word/line/
                   block geometry, per-word confidence, skew angle, rotation,
                   language, DPI, timings.

Two engines, chosen from the UI:

    tesseract — pytesseract + the Tesseract binary. Fast, word-level
                confidence, hOCR/TSV/searchable-PDF output. Needs a one-time
                system install (set TESSERACT_CMD if it isn't on PATH).
    easyocr   — pip-only, deep-learning based, reuses the PyTorch that Stanza
                already installs. Better on photos, curved text and low
                contrast. Downloads its models once, then runs offline.

Everything degrades gracefully: if an engine isn't installed the module still
imports, `capabilities()` reports why, and the UI greys that option out.
"""

from __future__ import annotations

import base64
import copy
import io
import math
import os
import re
import time
from typing import Any, Iterator

# ----------------------------------------------------------------------------
# Optional dependencies — imported defensively so a missing one never stops
# the whole app from booting. Each failure reason is surfaced by capabilities().
# ----------------------------------------------------------------------------

try:
    from PIL import Image, ImageEnhance, ImageFilter, ImageOps

    _PIL_ERR = None
except Exception as e:  # pragma: no cover
    Image = ImageEnhance = ImageFilter = ImageOps = None  # type: ignore
    _PIL_ERR = str(e)

try:
    import numpy as np

    _NUMPY_ERR = None
except Exception as e:  # pragma: no cover
    np = None  # type: ignore
    _NUMPY_ERR = str(e)

try:
    import fitz  # PyMuPDF

    fitz.no_recommend_layout()  # it advertises a package each time a table is looked for

    _FITZ_ERR = None
except Exception as e:  # pragma: no cover
    fitz = None  # type: ignore
    _FITZ_ERR = str(e)

try:
    import pytesseract

    _TESS_IMPORT_ERR = None
except Exception as e:  # pragma: no cover
    pytesseract = None  # type: ignore
    _TESS_IMPORT_ERR = str(e)

# cv2 is optional: when present it gives better denoising and a more robust
# deskew. Without it we fall back to Pillow + NumPy equivalents.
try:
    import cv2

    _CV2 = True
except Exception:  # pragma: no cover
    cv2 = None  # type: ignore
    _CV2 = False


# ----------------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------------

# Windows installs Tesseract outside PATH by default; config.env can point here.
TESSERACT_CMD = os.environ.get("TESSERACT_CMD", "").strip()
if TESSERACT_CMD and pytesseract is not None:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD

# Where EasyOCR keeps its downloaded weights (so they survive between runs).
EASYOCR_DIR = os.environ.get("EASYOCR_MODEL_DIR", "").strip() or None

DEFAULT_ENGINE = os.environ.get("OCR_ENGINE", "auto").strip().lower()
DEFAULT_DPI = int(os.environ.get("OCR_DPI", "300"))
MAX_PAGES = int(os.environ.get("OCR_MAX_PAGES", "300"))
# Cap the rendered pixel count so a 600-DPI A0 poster can't exhaust memory.
MAX_PIXELS = int(os.environ.get("OCR_MAX_PIXELS", str(40_000_000)))

IMAGE_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp", ".ppm", ".pgm",
}
DOC_EXTENSIONS = {".pdf"}
ALLOWED_EXTENSIONS = IMAGE_EXTENSIONS | DOC_EXTENSIONS

# Pillow and MuPDF go by a file's contents, not its name, and know many formats
# that are not page images. Only these may be opened, whatever a file is called.
IMAGE_FORMATS = ("PNG", "JPEG", "TIFF", "BMP", "GIF", "WEBP", "PPM")
if Image is not None:
    Image.MAX_IMAGE_PIXELS = 100_000_000  # refused above twice this


def _open_image(path: str):
    return Image.open(path, formats=IMAGE_FORMATS)


def _open_pdf(path: str):
    doc = fitz.open(path, filetype="pdf")
    if not doc.is_pdf:
        doc.close()
        raise ValueError("This file is not a PDF.")
    if doc.needs_pass:
        doc.close()
        raise ValueError("This PDF is locked with a password. Save an unlocked copy first.")
    return doc

# UI language code -> (tesseract code, easyocr code)
LANGUAGES: dict[str, dict[str, str]] = {
    "en": {"name": "English", "tesseract": "eng", "easyocr": "en"},
    "ta": {"name": "Tamil", "tesseract": "tam", "easyocr": "ta"},
    "hi": {"name": "Hindi", "tesseract": "hin", "easyocr": "hi"},
    "ml": {"name": "Malayalam", "tesseract": "mal", "easyocr": "ml"},
    "te": {"name": "Telugu", "tesseract": "tel", "easyocr": "te"},
    "kn": {"name": "Kannada", "tesseract": "kan", "easyocr": "kn"},
    "fr": {"name": "French", "tesseract": "fra", "easyocr": "fr"},
    "de": {"name": "German", "tesseract": "deu", "easyocr": "de"},
    "es": {"name": "Spanish", "tesseract": "spa", "easyocr": "es"},
    "ar": {"name": "Arabic", "tesseract": "ara", "easyocr": "ar"},
}

# One-click bundles so a clinician never has to reason about PSM numbers.
PRESETS: dict[str, dict[str, Any]] = {
    "clean-scan": {
        "label": "Clean scan",
        "hint": "Flatbed scan of a printed page. Fast and accurate.",
        "settings": {
            "engine": "tesseract", "dpi": 300, "psm": 3, "oem": 3,
            "grayscale": True, "deskew": True, "denoise": False,
            "binarize": True, "contrast": 1.0, "sharpen": False,
            "min_confidence": 0,
        },
    },
    "photo": {
        "label": "Photo / phone camera",
        "hint": "Uneven lighting, slight angle, coloured background.",
        "settings": {
            "engine": "tesseract", "dpi": 300, "psm": 3, "oem": 3,
            "grayscale": True, "deskew": True, "denoise": True,
            "binarize": False, "contrast": 1.5, "sharpen": True,
            "min_confidence": 0,
        },
    },
    "dense-text": {
        "label": "Dense text",
        "hint": "Small print, journals, multi-column reports.",
        "settings": {
            "engine": "tesseract", "dpi": 400, "psm": 1, "oem": 3,
            "grayscale": True, "deskew": True, "denoise": False,
            "binarize": True, "contrast": 1.2, "sharpen": True,
            "min_confidence": 0,
        },
    },
    "faint-handwriting": {
        "label": "Faint / handwriting-ish",
        "hint": "Pale photocopies, forms, block handwriting. Slowest.",
        "settings": {
            "engine": "easyocr", "dpi": 400, "psm": 11, "oem": 3,
            "grayscale": True, "deskew": True, "denoise": True,
            "binarize": False, "contrast": 1.8, "sharpen": True,
            "min_confidence": 15,
        },
    },
}

PSM_MODES = [
    (0, "Orientation & script detection only"),
    (1, "Automatic with orientation detection"),
    (3, "Fully automatic (default)"),
    (4, "Single column of variable-size text"),
    (5, "Single vertical block"),
    (6, "Single uniform block of text"),
    (7, "Single text line"),
    (8, "Single word"),
    (11, "Sparse text — find as much as possible"),
    (12, "Sparse text with orientation detection"),
    (13, "Raw line, bypass Tesseract layout"),
]

OEM_MODES = [
    (0, "Legacy only"),
    (1, "Neural LSTM only"),
    (2, "Legacy + LSTM"),
    (3, "Default — whatever is available"),
]


# ----------------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------------


class Settings:
    """Normalised, validated OCR settings coming from the UI."""

    def __init__(self, raw: dict[str, Any] | None = None):
        raw = dict(raw or {})

        preset = str(raw.get("preset") or "").strip()
        if preset in PRESETS:
            merged = dict(PRESETS[preset]["settings"])
            # Explicit UI values still win over the preset.
            merged.update({k: v for k, v in raw.items() if v is not None})
            raw = merged
        self.preset = preset

        self.engine = _one_of(raw.get("engine"), ("auto", "tesseract", "easyocr"),
                              DEFAULT_ENGINE if DEFAULT_ENGINE in
                              ("auto", "tesseract", "easyocr") else "auto")
        # auto  = use the embedded text layer where one exists, OCR the rest
        # text  = only read embedded text, never OCR
        # ocr   = always rasterise and OCR, even if a text layer exists
        self.mode = _one_of(raw.get("mode"), ("auto", "text", "ocr"), "auto")

        langs = raw.get("languages") or raw.get("language") or ["en"]
        if isinstance(langs, str):
            langs = [p for p in re.split(r"[,\s+]+", langs) if p]
        self.languages = [l for l in langs if l in LANGUAGES] or ["en"]

        self.dpi = _clamp_int(raw.get("dpi"), 72, 600, DEFAULT_DPI)
        self.pages = str(raw.get("pages") or "").strip()  # "1-3,7" — blank = all

        # Preprocessing
        self.grayscale = _bool(raw.get("grayscale"), True)
        self.deskew = _bool(raw.get("deskew"), True)
        self.denoise = _bool(raw.get("denoise"), False)
        self.binarize = _bool(raw.get("binarize"), False)
        self.sharpen = _bool(raw.get("sharpen"), False)
        self.invert = _bool(raw.get("invert"), False)
        self.contrast = _clamp_float(raw.get("contrast"), 0.5, 3.0, 1.0)

        # Tesseract tuning (advanced)
        self.psm = _clamp_int(raw.get("psm"), 0, 13, 3)
        self.oem = _clamp_int(raw.get("oem"), 0, 3, 3)
        # This becomes part of Tesseract's command line. On Windows quotes don't
        # hold it together there, so a space would let someone add options of
        # their own, such as one that overwrites a file. Hence no spaces at all.
        self.whitelist = "".join(
            c for c in str(raw.get("whitelist") or "")
            if c.isprintable() and not c.isspace() and c not in "\"'\\")[:200]
        self.min_confidence = _clamp_float(raw.get("min_confidence"), 0, 100, 0)

        # Output extras
        self.include_images = _bool(raw.get("include_images"), True)
        self.include_hocr = _bool(raw.get("include_hocr"), False)
        self.preview_width = _clamp_int(raw.get("preview_width"), 200, 2000, 900)

    # -- derived ------------------------------------------------------------

    def tesseract_langs(self) -> str:
        return "+".join(LANGUAGES[l]["tesseract"] for l in self.languages)

    def easyocr_langs(self) -> list[str]:
        # EasyOCR can only combine languages that share a script; English is
        # the one universal companion, so keep en + the first non-Latin one.
        codes = [LANGUAGES[l]["easyocr"] for l in self.languages]
        non_latin = [c for c in codes if c not in _LATIN]
        if non_latin:
            keep = [non_latin[0]]
            if "en" in codes:
                keep.append("en")
            return keep
        return codes or ["en"]

    def tesseract_config(self) -> str:
        cfg = f"--oem {self.oem} --psm {self.psm}"
        if self.whitelist:
            cfg += f" -c tessedit_char_whitelist={self.whitelist}"
        return cfg

    def to_dict(self) -> dict[str, Any]:
        return {
            "preset": self.preset, "engine": self.engine, "mode": self.mode,
            "languages": self.languages, "dpi": self.dpi, "pages": self.pages,
            "grayscale": self.grayscale, "deskew": self.deskew,
            "denoise": self.denoise, "binarize": self.binarize,
            "sharpen": self.sharpen, "invert": self.invert,
            "contrast": self.contrast, "psm": self.psm, "oem": self.oem,
            "whitelist": self.whitelist, "min_confidence": self.min_confidence,
            "include_images": self.include_images,
            "include_hocr": self.include_hocr,
        }


def _one_of(value, allowed, default):
    v = str(value or "").strip().lower()
    return v if v in allowed else default


def _bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _clamp_int(value, lo, hi, default):
    try:
        return max(lo, min(hi, int(float(value))))
    except (TypeError, ValueError):
        return default


def _clamp_float(value, lo, hi, default):
    try:
        return max(lo, min(hi, round(float(value), 3)))
    except (TypeError, ValueError):
        return default


# ----------------------------------------------------------------------------
# Capability probing — drives the UI (greys out an engine that isn't installed)
# ----------------------------------------------------------------------------

_easyocr_readers: dict[str, Any] = {}
_tess_langs_cache: list[str] | None = None


def _tesseract_status() -> dict[str, Any]:
    if pytesseract is None:
        return {"ok": False, "reason": f"pytesseract not installed ({_TESS_IMPORT_ERR})"}
    try:
        version = str(pytesseract.get_tesseract_version())
    except Exception as e:
        return {
            "ok": False,
            "reason": (
                "Tesseract binary not found. Install it "
                "(Windows: https://github.com/UB-Mannheim/tesseract/wiki) and, if it "
                "isn't on PATH, set TESSERACT_CMD in config.env. "
                f"[{e}]"
            ),
        }
    global _tess_langs_cache
    if _tess_langs_cache is None:
        try:
            _tess_langs_cache = list(pytesseract.get_languages(config=""))
        except Exception:
            _tess_langs_cache = []
    installed = _tess_langs_cache
    supported = [
        code for code, meta in LANGUAGES.items()
        if not installed or meta["tesseract"] in installed
    ]
    return {
        "ok": True,
        "version": version,
        "traineddata": installed,
        "languages": supported,
    }


def _easyocr_status() -> dict[str, Any]:
    try:
        import easyocr  # noqa: F401
    except Exception as e:
        return {
            "ok": False,
            "reason": (
                "easyocr not installed. Run: pip install easyocr "
                f"[{e}]"
            ),
        }
    return {
        "ok": True,
        "languages": [code for code in LANGUAGES if code not in _NOT_IN_EASYOCR],
        "loaded": sorted(_easyocr_readers.keys()),
        "note": "Downloads a detector/recogniser model on first use, then offline.",
    }


def capabilities() -> dict[str, Any]:
    """Everything the UI needs to render the settings panel."""
    tess = _tesseract_status()
    easy = _easyocr_status()
    return {
        "ok": bool(tess.get("ok") or easy.get("ok")),
        "pdf": {"ok": fitz is not None, "reason": _FITZ_ERR},
        "pillow": {"ok": Image is not None, "reason": _PIL_ERR},
        "numpy": {"ok": np is not None, "reason": _NUMPY_ERR},
        "opencv": {"ok": _CV2},
        "engines": {"tesseract": tess, "easyocr": easy},
        "languages": {
            code: {"name": meta["name"]} for code, meta in LANGUAGES.items()
        },
        "presets": {
            key: {"label": p["label"], "hint": p["hint"], "settings": p["settings"]}
            for key, p in PRESETS.items()
        },
        "psm_modes": [{"value": v, "label": l} for v, l in PSM_MODES],
        "oem_modes": [{"value": v, "label": l} for v, l in OEM_MODES],
        "extensions": sorted(ALLOWED_EXTENSIONS),
        "defaults": Settings().to_dict(),
        "max_pages": MAX_PAGES,
    }


def is_available() -> dict[str, Any]:
    """Compact status for /api/health."""
    caps = capabilities()
    return {
        "ok": caps["ok"],
        "tesseract": caps["engines"]["tesseract"].get("ok", False),
        "easyocr": caps["engines"]["easyocr"].get("ok", False),
        "pdf": caps["pdf"]["ok"],
    }


def _get_easyocr_reader(langs: list[str]):
    key = "+".join(sorted(langs))
    reader = _easyocr_readers.get(key)
    if reader is None:
        import easyocr

        reader = easyocr.Reader(
            langs, gpu=False, verbose=False, model_storage_directory=EASYOCR_DIR
        )
        _easyocr_readers[key] = reader
    return reader


# ----------------------------------------------------------------------------
# Image preprocessing
# ----------------------------------------------------------------------------


def _estimate_skew(img) -> float:
    """Estimate page skew in degrees (positive = rotated counter-clockwise).

    Projection-profile method: rotate through candidate angles and keep the one
    whose horizontal ink-per-row profile has the sharpest peaks — that is the
    angle at which text lines are level. Cheap, robust for +/-10 degrees, and
    needs nothing beyond NumPy.
    """
    if np is None or Image is None:
        return 0.0
    try:
        small = img.convert("L")
        # Work at a small size; skew is a global property, detail is wasted.
        w, h = small.size
        scale = min(1.0, 800.0 / max(w, h))
        if scale < 1.0:
            small = small.resize((max(1, int(w * scale)), max(1, int(h * scale))))
        arr = np.asarray(small, dtype=np.float32)
        ink = 255.0 - arr  # dark text on light paper -> high values
        thresh = ink.mean() + ink.std()
        ink = (ink > thresh).astype(np.float32)
        if ink.sum() < 50:
            return 0.0

        def score(angle: float) -> float:
            if angle == 0:
                rot = ink
            else:
                rot = np.asarray(
                    Image.fromarray((ink * 255).astype("uint8")).rotate(
                        angle, resample=Image.BILINEAR, fillcolor=0
                    ),
                    dtype=np.float32,
                ) / 255.0
            profile = rot.sum(axis=1)
            return float(((profile[1:] - profile[:-1]) ** 2).sum())

        # Coarse sweep, then refine around the winner.
        best_angle, best = 0.0, score(0.0)
        for a in np.arange(-8.0, 8.01, 1.0):
            s = score(float(a))
            if s > best:
                best, best_angle = s, float(a)
        for a in np.arange(best_angle - 0.9, best_angle + 0.91, 0.2):
            s = score(float(a))
            if s > best:
                best, best_angle = s, float(a)
        return round(best_angle, 2)
    except Exception:
        return 0.0


# The scripts Tesseract tells apart, as our language codes.
SCRIPTS = {"Latin": "en", "Tamil": "ta", "Devanagari": "hi", "Malayalam": "ml",
           "Telugu": "te", "Kannada": "kn", "Arabic": "ar"}
_LATIN = {"en", "fr", "de", "es"}
# EasyOCR's Tamil model does not load, and it has none for Malayalam.
_NOT_IN_EASYOCR = {"ta", "ml"}


def _orientation(img) -> dict[str, Any] | None:
    """How far the page must be turned to be upright, and its script, if Tesseract can say."""
    if pytesseract is None:
        return None
    try:
        osd = pytesseract.image_to_osd(img, output_type=pytesseract.Output.DICT)
    except Exception:  # too little text, or no Tesseract
        return None
    return {
        "rotate": osd.get("rotate"),
        "orientation_confidence": osd.get("orientation_conf"),
        "script": osd.get("script"),
        "script_confidence": osd.get("script_conf"),
    }


def _reads_better_turned(img, turn: int, s: Settings) -> bool:
    """Settle a doubtful direction by reading the page both ways."""
    def sure(page) -> float:
        page.thumbnail((2000, 2000))
        data = pytesseract.image_to_data(page, lang=s.tesseract_langs(), config="--psm 3",
                                         output_type=pytesseract.Output.DICT)
        return sum(float(c) for c, t in zip(data["conf"], data["text"])
                   if t.strip() and float(c) > 60)
    try:
        return sure(img.rotate(-turn, expand=True)) > 1.2 * sure(img.copy())
    except Exception:
        return False


def _even_light(gray):
    """Make the paper equally white everywhere, so a shadow isn't taken for ink."""
    arr = np.asarray(gray, dtype=np.float32)
    small = gray.resize((max(1, gray.width // 16), max(1, gray.height // 16)), Image.BOX)
    # Text covers little of any patch, so its brightest part is the paper.
    paper = small.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.GaussianBlur(4))
    light = np.asarray(paper.resize(gray.size, Image.BILINEAR), dtype=np.float32)
    # A dark patch this deep is a picture or a dark page, not a shadow.
    light = np.maximum(light, 60)
    return Image.fromarray(np.minimum(arr / light * 255, 255).astype("uint8"))


def _long_runs(ink, length: int):
    """The pixels of ink that are part of a horizontal run of at least this length."""
    padded = np.zeros((ink.shape[0], ink.shape[1] + 2), dtype=np.int8)
    padded[:, 1:-1] = ink
    edges = np.diff(padded, axis=1).ravel()
    starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
    long = ends - starts >= length
    marks = np.zeros(edges.size + 1, dtype=np.int32)
    marks[starts[long]] = 1
    marks[ends[long]] -= 1
    return np.cumsum(marks[:-1]).reshape(ink.shape[0], -1)[:, :-1] > 0


def _spans(on, gap: int = 12) -> list[tuple[int, int]]:
    """Where on is true, as (start, end), taking places less than gap apart together."""
    places = np.flatnonzero(on)
    if not len(places):
        return []
    return [(int(g[0]), int(g[-1]) + 1)
            for g in np.split(places, np.flatnonzero(np.diff(places) > gap) + 1)]


def _take_out_rules(gray) -> tuple[Any, list[dict[str, list[int]]]]:
    """Remove a table's ruled lines, which make Tesseract skip the text between them.

    Also returns where the rows and columns of each table are divided.
    """
    # Slightly thickened, so that a faint or tilted line in a photo stays whole.
    ink = np.asarray(gray.filter(ImageFilter.MinFilter(3))) < 190
    # A dark table top around the page, or a picture, is not a line.
    solid = Image.fromarray((ink * 255).astype("uint8")).reduce(4).point(lambda v: 255 * (v > 200))
    solid = solid.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.MaxFilter(9)).resize(gray.size)
    ink &= np.asarray(solid) == 0
    # Longer than any letter stroke, and short enough to survive a slight tilt.
    across = _long_runs(ink, max(80, gray.width // 25))
    down = _long_runs(ink.T, max(60, gray.height // 60)).T
    tables, rules = [], np.zeros_like(ink)
    for top, bottom in _spans(down.any(axis=1)):
        part = slice(max(0, top - 8), bottom + 8)
        wide = np.flatnonzero(across[part].any(axis=0))
        if bottom - top < 40 or not len(wide):
            continue
        middles = lambda spans, first=0: [first + (a + b) // 2 for a, b in spans]
        rows = middles(_spans(across[part].sum(axis=1) > np.ptp(wide) * 0.5), part.start)
        columns = middles(_spans(down[top:bottom].sum(axis=0) > (bottom - top) * 0.5))
        # The edge of the page is not a column: columns are where the row lines run.
        run = [np.flatnonzero(across[max(0, y - 2):y + 3].any(axis=0)) for y in rows]
        if run:
            left, right = min(r[0] for r in run) - 9, max(r[-1] for r in run) + 9
            columns = [x for x in columns if left <= x <= right]
        # One cell is only a frame around something.
        if len(rows) > 1 and len(columns) > 1 and len(rows) + len(columns) > 5:
            tables.append({"rows": rows, "columns": columns})
            for y in rows:
                near = slice(max(0, y - 9), y + 10)
                rules[near] |= across[near]
            for x in columns:
                near = slice(max(0, x - 9), x + 10)
                rules[part, near] |= down[part, near]
    if not tables:
        return gray, []
    rules = np.asarray(Image.fromarray((rules * 255).astype("uint8")).filter(ImageFilter.MaxFilter(3)))
    return Image.fromarray(np.where(rules > 0, 255, np.asarray(gray)).astype("uint8")), tables


def _table_block(words: list[dict[str, Any]], cells: list[list[Any]]) -> dict[str, Any] | None:
    """The words of a table as one block: a line for each row, with tabs between columns.

    cells holds, for each row, the (x0, y0, x1, y1) of each column, or None.
    """
    lines = []
    for r, row in enumerate(cells):
        texts, inside = [], []
        for cell in row:
            here = [w for w in words if cell and
                    cell[0] <= w["bbox"][0] + w["bbox"][2] / 2 < cell[2] and
                    cell[1] <= w["bbox"][1] + w["bbox"][3] / 2 < cell[3]]
            texts.append(" ".join(w["text"] for w in here))
            inside += here
        if inside:
            lines.append({
                "id": f"r{r}", "text": "\t".join(texts), "words": inside,
                "bbox": _union([w["bbox"] for w in inside]),
                "confidence": round(sum(w["confidence"] for w in inside) / len(inside), 1),
            })
    if not lines:
        return None
    return {"id": "table", "bbox": _union([l["bbox"] for l in lines]), "lines": lines,
            "confidence": round(sum(l["confidence"] for l in lines) / len(lines), 1)}


def _with_tables(blocks: list[dict[str, Any]], tables: list[dict[str, Any] | None]) -> dict[str, Any]:
    """Put each table among the other blocks, before the first one that starts below it."""
    blocks = list(blocks)
    for n, table in enumerate(t for t in tables if t):
        table["id"] = f"table{n + 1}"
        below = [i for i, b in enumerate(blocks) if b["bbox"][1] >= table["bbox"][1]]
        blocks.insert(below[0] if below else len(blocks), table)
    return {"blocks": blocks,
            "text": "\n\n".join("\n".join(l["text"] for l in b["lines"]) for b in blocks).strip()}


def preprocess(img, s: Settings) -> tuple[Any, dict[str, Any]]:
    """Apply the UI-selected cleanup steps. Returns (image, what-was-done)."""
    applied: dict[str, Any] = {"skew_angle": 0.0, "steps": [], "notes": []}
    if Image is None:
        return img, applied

    found = _orientation(img)
    if found:
        applied["orientation"] = found
        turn = found["rotate"]
        if turn and (found["orientation_confidence"] >= 2 or _reads_better_turned(img, turn, s)):
            img = img.rotate(-turn, expand=True)
            applied["steps"].append(f"turned {turn}°")

    if s.deskew:
        angle = _estimate_skew(img)
        applied["skew_angle"] = angle
        if abs(angle) >= 0.15:
            img = img.rotate(
                angle, resample=Image.BICUBIC, expand=True, fillcolor="white"
            )
            applied["steps"].append(f"deskew {angle:+.2f}°")

    if s.grayscale or s.binarize:
        img = img.convert("L")
        if s.grayscale:
            applied["steps"].append("grayscale")

    if s.invert:
        img = ImageOps.invert(img.convert("L"))
        applied["steps"].append("invert")

    if np is not None and img.mode == "L" and np.median(np.asarray(img)) > 100:
        img = _even_light(img)
        applied["steps"].append("even light")
        img, applied["tables"] = _take_out_rules(img)
        if applied["tables"]:
            applied["steps"].append("table lines removed")

    if s.denoise:
        if _CV2 and np is not None:
            arr = np.asarray(img)
            if arr.ndim == 2:
                arr = cv2.fastNlMeansDenoising(arr, None, 10, 7, 21)
            else:
                arr = cv2.fastNlMeansDenoisingColored(arr, None, 10, 10, 7, 21)
            img = Image.fromarray(arr)
        else:
            img = img.filter(ImageFilter.MedianFilter(size=3))
        applied["steps"].append("denoise")

    if abs(s.contrast - 1.0) > 0.01:
        img = ImageEnhance.Contrast(img).enhance(s.contrast)
        applied["steps"].append(f"contrast ×{s.contrast:g}")

    if s.sharpen:
        img = img.filter(ImageFilter.UnsharpMask(radius=2, percent=150, threshold=3))
        applied["steps"].append("sharpen")

    if s.binarize:
        img, thr = _binarize(img)
        applied["steps"].append(f"binarize (Otsu {thr})")
        applied["otsu_threshold"] = thr

    return img, applied


def _binarize(img) -> tuple[Any, int]:
    """Otsu threshold. Uses OpenCV when available, NumPy otherwise."""
    gray = img.convert("L")
    if _CV2 and np is not None:
        arr = np.asarray(gray)
        thr, out = cv2.threshold(arr, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        return Image.fromarray(out), int(thr)
    if np is None:
        return gray.point(lambda p: 255 if p > 128 else 0, mode="L"), 128
    arr = np.asarray(gray)
    hist = np.bincount(arr.ravel(), minlength=256).astype(np.float64)
    total = hist.sum()
    omega = np.cumsum(hist) / total
    mu = np.cumsum(hist * np.arange(256)) / total
    mu_t = mu[-1]
    denom = omega * (1 - omega)
    denom[denom == 0] = 1e-9
    sigma_b = (mu_t * omega - mu) ** 2 / denom
    thr = int(np.argmax(sigma_b))
    return Image.fromarray(((arr > thr) * 255).astype("uint8")), thr


# ----------------------------------------------------------------------------
# Page loading
# ----------------------------------------------------------------------------


def parse_page_range(spec: str, total: int) -> list[int]:
    """"1-3,7,10-" -> [0,1,2,6,9]  (0-based, clamped, de-duplicated, sorted)."""
    if not spec.strip():
        return list(range(total))
    wanted: set[int] = set()
    for chunk in re.split(r"[,\s]+", spec.strip()):
        if not chunk:
            continue
        m = re.fullmatch(r"(\d+)?\s*-\s*(\d+)?", chunk)
        if m:
            start = int(m.group(1)) if m.group(1) else 1
            end = int(m.group(2)) if m.group(2) else total
        elif chunk.isdigit():
            start = end = int(chunk)
        else:
            raise ValueError(
                f"Page range '{chunk}' isn't valid. Use e.g. 1-3,7 or 2- for 2 onwards."
            )
        if start > end:
            start, end = end, start
        for p in range(max(1, start), min(total, end) + 1):
            wanted.add(p - 1)
    if not wanted:
        raise ValueError(f"Page range selects no pages (document has {total}).")
    return sorted(wanted)


def _render_page(page, dpi: int):
    """Rasterise a PDF page at the requested DPI, respecting the pixel cap."""
    zoom = dpi / 72.0
    rect = page.rect
    est = (rect.width * zoom) * (rect.height * zoom)
    if est > MAX_PIXELS:
        zoom *= math.sqrt(MAX_PIXELS / est)
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
    return img, round(zoom * 72.0)


def _open_document(path: str, filename: str) -> tuple[Any, bool, int]:
    """(document, whether it is a PDF, number of pages). An image is opened too."""
    if os.path.splitext(filename or path)[1].lower() == ".pdf":
        doc = _open_pdf(path)
        return doc, True, doc.page_count
    image = _open_image(path)
    # Only TIFF has pages. The frames of a GIF or WebP are an animation.
    return image, False, getattr(image, "n_frames", 1) if image.format == "TIFF" else 1


def _page_range(spec: str, total: int) -> list[int]:
    pages = parse_page_range(spec, total)
    if len(pages) > MAX_PAGES:
        raise ValueError(f"{len(pages)} pages are selected; the limit is {MAX_PAGES} at a time. "
                         f"Type a range under Pages, such as 1-{MAX_PAGES}.")
    return pages


def _page_image(doc, idx: int, is_pdf: bool, s: Settings) -> tuple[Any, int]:
    """The page as a picture, and its resolution."""
    if is_pdf:
        return _render_page(doc[idx], s.dpi)
    if getattr(doc, "n_frames", 1) > 1:
        doc.seek(idx)
    dpi = doc.info.get("dpi")
    img = doc
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass
    img = img.convert("RGB")
    if img.width * img.height > MAX_PIXELS:
        scale = math.sqrt(MAX_PIXELS / (img.width * img.height))
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))))
    return img, int(dpi[0]) if dpi and dpi[0] else s.dpi


def _digital_text(page) -> dict[str, Any]:
    """Pull the embedded text layer out of a PDF page, with full geometry.

    PyMuPDF hands back the same block -> line -> span structure the PDF itself
    uses, so digital pages come out with real word boxes and no OCR guessing.
    Confidence is reported as 100: this text is not a prediction.
    """
    raw = page.get_text("dict")
    blocks: list[dict[str, Any]] = []
    words_flat = page.get_text("words")  # (x0,y0,x1,y1,word,block,line,word_no)
    by_line: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for w in words_flat:
        x0, y0, x1, y1, text, bno, lno, wno = w[:8]
        by_line.setdefault((bno, lno), []).append(
            {
                "text": text,
                "bbox": [round(x0, 1), round(y0, 1), round(x1 - x0, 1), round(y1 - y0, 1)],
                "confidence": 100.0,
                "word_num": wno,
            }
        )

    b_index = 0
    for block in raw.get("blocks", []):
        if block.get("type") != 0:  # 0 = text, 1 = image
            continue
        lines = []
        for l_index, line in enumerate(block.get("lines", [])):
            spans = line.get("spans", [])
            text = "".join(sp.get("text", "") for sp in spans).strip()
            if not text:
                continue
            x0, y0, x1, y1 = line.get("bbox", (0, 0, 0, 0))
            fonts = sorted({sp.get("font", "") for sp in spans if sp.get("font")})
            sizes = [round(sp.get("size", 0), 1) for sp in spans if sp.get("size")]
            lines.append(
                {
                    "id": f"b{b_index}l{l_index}",
                    "text": text,
                    "bbox": [round(x0, 1), round(y0, 1), round(x1 - x0, 1), round(y1 - y0, 1)],
                    "confidence": 100.0,
                    "direction": [round(v, 3) for v in line.get("dir", (1, 0))],
                    "fonts": fonts,
                    "font_size": sizes[0] if sizes else None,
                    "words": by_line.get((block.get("number", b_index), l_index), []),
                }
            )
        if not lines:
            continue
        x0, y0, x1, y1 = block.get("bbox", (0, 0, 0, 0))
        blocks.append(
            {
                "id": f"b{b_index}",
                "bbox": [round(x0, 1), round(y0, 1), round(x1 - x0, 1), round(y1 - y0, 1)],
                "confidence": 100.0,
                "lines": lines,
            }
        )
        b_index += 1

    tables, areas = [], []
    for table in _ruled_tables(page):
        x0, y0, x1, y1 = table.bbox
        words = [w for line in by_line.values() for w in line]
        tables.append(_table_block(words, [row.cells for row in table.rows]))
        if tables[-1]:
            areas.append((x0, y0, x1, y1))
    if not areas:
        text = "\n".join("\n".join(l["text"] for l in b["lines"]) for b in blocks).strip()
        return {"blocks": blocks, "text": text}
    outside = lambda l: not any(
        x0 <= l["bbox"][0] + l["bbox"][2] / 2 < x1 and y0 <= l["bbox"][1] + l["bbox"][3] / 2 < y1
        for x0, y0, x1, y1 in areas)
    for block in blocks:
        block["lines"] = [l for l in block["lines"] if outside(l)]
        block["bbox"] = _union([l["bbox"] for l in block["lines"]])
    return _with_tables([b for b in blocks if b["lines"]], tables)


def _ruled_tables(page) -> list[Any]:
    try:
        if not page.get_cdrawings():
            return []
        return [t for t in page.find_tables().tables if t.row_count > 1 and t.col_count > 1]
    except Exception:  # the plain text is still right
        return []


def _is_scan_with_a_caption(page, digital: dict[str, Any]) -> bool:
    """Whether the page is a picture whose own text layer is only a header or a stamp."""
    size = abs(page.rect)
    for image in page.get_image_info():
        box = fitz.Rect(image["bbox"]) & page.rect
        if box.is_empty or abs(box) < 0.25 * size:
            continue
        outside = sum(len(l["text"]) for b in digital["blocks"] for l in b["lines"])
        over = sum(len(l["text"]) for b in digital["blocks"] for l in b["lines"]
                   if fitz.Point(l["bbox"][0] + l["bbox"][2] / 2,
                                 l["bbox"][1] + l["bbox"][3] / 2) in box)
        # Text over the picture is a layer that an earlier reading put there.
        if over < 100 and outside < 300:
            return True
    return False


# ----------------------------------------------------------------------------
# OCR engines
# ----------------------------------------------------------------------------


def _ocr_tesseract(img, s: Settings) -> dict[str, Any]:
    """Run Tesseract and rebuild its flat TSV into block/line/word structure."""
    if pytesseract is None:
        raise RuntimeError("pytesseract is not installed.")
    status = _tesseract_status()
    if not status.get("ok"):
        raise RuntimeError(status.get("reason", "Tesseract is unavailable."))

    installed = status.get("traineddata") or []
    missing = [
        LANGUAGES[l]["tesseract"] for l in s.languages
        if installed and LANGUAGES[l]["tesseract"] not in installed
    ]
    if missing:
        raise RuntimeError(
            "Tesseract is missing language data for: " + ", ".join(missing)
            + ". Install the matching .traineddata files (tessdata folder), "
            "or switch the engine to EasyOCR."
        )

    config = s.tesseract_config()
    lang = s.tesseract_langs()
    data = pytesseract.image_to_data(
        img, lang=lang, config=config, output_type=pytesseract.Output.DICT
    )

    n = len(data.get("text", []))
    blocks: dict[int, dict[str, Any]] = {}
    dropped = 0
    for i in range(n):
        text = (data["text"][i] or "").strip()
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            conf = -1.0
        if not text or conf < 0:
            continue
        if conf < s.min_confidence:
            dropped += 1
            continue
        bno, pno, lno, wno = (
            data["block_num"][i], data["par_num"][i],
            data["line_num"][i], data["word_num"][i],
        )
        block = blocks.setdefault(bno, {"id": f"b{bno}", "lines": {}})
        line = block["lines"].setdefault(
            (pno, lno), {"id": f"b{bno}p{pno}l{lno}", "words": []}
        )
        line["words"].append(
            {
                "text": text,
                "bbox": [data["left"][i], data["top"][i], data["width"][i], data["height"][i]],
                "confidence": round(conf, 1),
                "word_num": wno,
                "par_num": pno,
                "line_num": lno,
            }
        )

    out_blocks = []
    for bno in sorted(blocks):
        lines_out = []
        for key in sorted(blocks[bno]["lines"]):
            line = blocks[bno]["lines"][key]
            words = sorted(line["words"], key=lambda w: w["word_num"])
            if not words:
                continue
            lines_out.append(
                {
                    "id": line["id"],
                    "text": " ".join(w["text"] for w in words),
                    "bbox": _union([w["bbox"] for w in words]),
                    "confidence": round(
                        sum(w["confidence"] for w in words) / len(words), 1
                    ),
                    "words": words,
                }
            )
        if not lines_out:
            continue
        out_blocks.append(
            {
                "id": f"b{bno}",
                "bbox": _union([l["bbox"] for l in lines_out]),
                "confidence": round(
                    sum(l["confidence"] for l in lines_out) / len(lines_out), 1
                ),
                "lines": lines_out,
            }
        )

    text = "\n\n".join(
        "\n".join(l["text"] for l in b["lines"]) for b in out_blocks
    ).strip()

    result: dict[str, Any] = {
        "blocks": out_blocks,
        "text": text,
        "dropped_low_confidence": dropped,
        "engine_detail": f"tesseract {status.get('version')} · {lang} · {config}",
    }

    if s.include_hocr:
        try:
            result["hocr"] = pytesseract.image_to_pdf_or_hocr(
                img, lang=lang, config=config, extension="hocr"
            ).decode("utf-8", errors="replace")
        except Exception:
            pass

    return result


def _ocr_easyocr(img, s: Settings) -> dict[str, Any]:
    """Run EasyOCR and group its detections into reading-order lines."""
    if np is None:
        raise RuntimeError("numpy is required for the EasyOCR engine.")
    langs = s.easyocr_langs()
    reader = _get_easyocr_reader(langs)
    arr = np.asarray(img.convert("RGB"))
    detections = reader.readtext(arr, detail=1, paragraph=False)

    words = []
    dropped = 0
    for box, text, conf in detections:
        text = (text or "").strip()
        if not text:
            continue
        conf_pct = round(float(conf) * 100, 1)
        if conf_pct < s.min_confidence:
            dropped += 1
            continue
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
        words.append(
            {
                "text": text,
                "bbox": [round(x0), round(y0), round(x1 - x0), round(y1 - y0)],
                "polygon": [[round(float(p[0])), round(float(p[1]))] for p in box],
                "confidence": conf_pct,
            }
        )

    # EasyOCR returns detections, not lines. Group boxes whose vertical centres
    # overlap into a line, then sort lines top-to-bottom and words left-to-right.
    words.sort(key=lambda w: (w["bbox"][1], w["bbox"][0]))
    lines: list[list[dict[str, Any]]] = []
    for w in words:
        cy = w["bbox"][1] + w["bbox"][3] / 2
        placed = False
        for line in lines:
            ly = sum(v["bbox"][1] + v["bbox"][3] / 2 for v in line) / len(line)
            lh = sum(v["bbox"][3] for v in line) / len(line)
            if abs(cy - ly) < max(6, lh * 0.6):
                line.append(w)
                placed = True
                break
        if not placed:
            lines.append([w])

    lines_out = []
    for i, line in enumerate(lines):
        line.sort(key=lambda w: w["bbox"][0])
        for j, w in enumerate(line):
            w["word_num"] = j + 1
            w["line_num"] = i + 1
        lines_out.append(
            {
                "id": f"l{i}",
                "text": " ".join(w["text"] for w in line),
                "bbox": _union([w["bbox"] for w in line]),
                "confidence": round(sum(w["confidence"] for w in line) / len(line), 1),
                "words": line,
            }
        )
    lines_out.sort(key=lambda l: l["bbox"][1])

    blocks = []
    if lines_out:
        blocks.append(
            {
                "id": "b0",
                "bbox": _union([l["bbox"] for l in lines_out]),
                "confidence": round(
                    sum(l["confidence"] for l in lines_out) / len(lines_out), 1
                ),
                "lines": lines_out,
            }
        )

    return {
        "blocks": blocks,
        "text": "\n".join(l["text"] for l in lines_out).strip(),
        "dropped_low_confidence": dropped,
        "engine_detail": f"easyocr · {'+'.join(langs)} · cpu",
    }


def _union(boxes: list[list[float]]) -> list[float]:
    if not boxes:
        return [0, 0, 0, 0]
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[0] + b[2] for b in boxes)
    y1 = max(b[1] + b[3] for b in boxes)
    return [round(x0, 1), round(y0, 1), round(x1 - x0, 1), round(y1 - y0, 1)]


def _for_this_page(s: Settings, engine: str, applied: dict[str, Any]) -> tuple[Settings, str]:
    """Add the language a page is plainly written in, and avoid an engine that can't read it."""
    found = applied.get("orientation") or {}
    code = SCRIPTS.get(found.get("script"))
    has_it = _LATIN & set(s.languages) if code == "en" else code in s.languages
    tesseract = _tesseract_status()
    if code and not has_it and found["script_confidence"] >= 2:
        name = "English" if code == "en" else LANGUAGES[code]["name"]
        if code in tesseract.get("languages", []):
            s = copy.copy(s)
            s.languages = [code, *s.languages]
            applied["notes"].append(f"This page looks {name}, so {name} was added to the languages.")
        else:
            applied["notes"].append(f"This page looks {name}, but {name} isn't installed here.")
    if engine == "easyocr" and _NOT_IN_EASYOCR & set(s.languages):
        name = LANGUAGES[next(l for l in s.languages if l in _NOT_IN_EASYOCR)]["name"]
        if not tesseract.get("ok"):
            raise RuntimeError(f"EasyOCR can't read {name}. Install Tesseract to read this page.")
        engine = "tesseract"
        applied["notes"].append(f"Read with Tesseract, because EasyOCR can't read {name}.")
    return s, engine


def _read(img, s: Settings, engine: str, tables: list[dict[str, list[int]]]) -> dict[str, Any]:
    """Read a prepared page: its tables cell by cell, the rest as running text."""
    run = _ocr_easyocr if engine == "easyocr" else _ocr_tesseract
    if not tables:
        return run(img, s)
    rest = img.copy()
    inside = copy.copy(s)
    inside.psm = 6  # one block of text: the other modes skip single letters and digits
    blocks, dropped = [], 0
    for t in tables:
        rows, columns = t["rows"], t["columns"]
        area = (columns[0], rows[0], columns[-1], rows[-1])
        read = run(img.crop(area), inside)
        dropped += read["dropped_low_confidence"]
        words = [w for b in read["blocks"] for l in b["lines"] for w in l["words"]]
        for w in words:
            w["bbox"][0] += area[0]
            w["bbox"][1] += area[1]
        blocks.append(_table_block(words, [
            [(x0, y0, x1, y1) for x0, x1 in zip(columns, columns[1:])]
            for y0, y1 in zip(rows, rows[1:])]))
        rest.paste(255, area)
    result = run(rest, s)
    result.update(_with_tables(result["blocks"], blocks))
    result["dropped_low_confidence"] += dropped
    return result


def _pick_engine(s: Settings) -> str:
    """Resolve engine='auto' against what is actually installed."""
    if s.engine in ("tesseract", "easyocr"):
        return s.engine
    if _tesseract_status().get("ok"):
        return "tesseract"
    if _easyocr_status().get("ok"):
        return "easyocr"
    raise RuntimeError(
        "No text extraction engine is available. Install Tesseract "
        "(https://github.com/UB-Mannheim/tesseract/wiki, then set TESSERACT_CMD "
        "in config.env) or run: pip install easyocr"
    )


# ----------------------------------------------------------------------------
# Main entry point
# ----------------------------------------------------------------------------


def process_stream(
    path: str, filename: str = "", settings: dict[str, Any] | None = None
) -> Iterator[dict[str, Any]]:
    """OCR a document, yielding events as each page finishes.

    Yields:
        {"type": "meta",  ...}                     once, up front
        {"type": "page",  "page": {...}}           per page, as it completes
        {"type": "done",  "document": {...}, "text": "..."}
        {"type": "error", "message": "..."}
    """
    s = Settings(settings)
    started = time.perf_counter()

    if Image is None:
        yield {"type": "error", "message": f"Pillow is not installed ({_PIL_ERR})."}
        return

    ext = os.path.splitext(filename or path)[1].lower()
    is_pdf = ext == ".pdf"
    if is_pdf and fitz is None:
        yield {
            "type": "error",
            "message": f"PyMuPDF is not installed, so PDFs can't be read ({_FITZ_ERR}).",
        }
        return

    engine_name = None
    doc = None
    try:
        doc, is_pdf, total_pages = _open_document(path, filename)
        page_indices = _page_range(s.pages, total_pages)

        # Only resolve/load an engine if we might actually OCR something.
        needs_ocr_engine = s.mode != "text"
        if needs_ocr_engine:
            engine_name = _pick_engine(s)

        yield {
            "type": "meta",
            "filename": filename or os.path.basename(path),
            "format": "pdf" if is_pdf else "image",
            "total_pages": total_pages,
            "selected_pages": [i + 1 for i in page_indices],
            "engine": engine_name,
            "settings": s.to_dict(),
            "pdf_metadata": (doc.metadata or {}) if is_pdf else None,
        }

        pages: list[dict[str, Any]] = []
        for n, idx in enumerate(page_indices, start=1):
            page_started = time.perf_counter()
            try:
                page_out = _process_page(doc, idx, s, engine_name, is_pdf)
            except Exception as e:
                page_out = {
                    "index": idx + 1,
                    "error": str(e),
                    "text": "",
                    "blocks": [],
                    "source": "error",
                }
            page_out["duration_ms"] = int((time.perf_counter() - page_started) * 1000)
            page_out["progress"] = {"current": n, "total": len(page_indices)}
            pages.append(page_out)
            yield {"type": "page", "page": page_out}

        yield {
            "type": "done",
            "document": _summarize(pages, s, engine_name, filename, started),
            "text": "\n\n".join(p.get("text", "") for p in pages).strip(),
        }
    except ValueError as e:
        yield {"type": "error", "message": str(e)}
    except Exception as e:
        yield {"type": "error", "message": f"{type(e).__name__}: {e}"}
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass


def _process_page(doc, idx, s: Settings, engine_name, is_pdf) -> dict[str, Any]:
    """OCR (or text-extract) one page and return its full record."""
    out: dict[str, Any] = {"index": idx + 1}

    digital: dict[str, Any] | None = None
    img = None
    rendered_dpi = s.dpi
    rotation = 0
    pdf_units = False

    if is_pdf:
        page = doc[idx]
        rotation = page.rotation
        out["page_size_pt"] = [round(page.rect.width, 1), round(page.rect.height, 1)]
        out["rotation"] = rotation
        out["images_embedded"] = len(page.get_images(full=True))

        if s.mode in ("auto", "text"):
            digital = _digital_text(page)
            # A page with a handful of stray characters (a scanner's header, a
            # stamp) is still a scan — require real content before trusting it.
            if s.mode == "auto" and (len(digital["text"].strip()) < 12
                                     or _is_scan_with_a_caption(page, digital)):
                digital = None
        if s.mode == "text":
            digital = digital or {"blocks": [], "text": ""}
    else:
        out["rotation"] = 0

    if digital is not None:
        # Coordinates are in PDF points (72/inch), not pixels.
        pdf_units = True
        out.update(
            {
                "source": "digital",
                "engine": "pymupdf",
                "engine_detail": "PyMuPDF embedded text layer",
                "text": digital["text"],
                "blocks": digital["blocks"],
                "mean_confidence": 100.0 if digital["text"] else 0.0,
                "preprocessing": {"steps": [], "skew_angle": 0.0},
                "dpi": 72,
                "coordinate_space": "pdf-points",
            }
        )
        width_px = out["page_size_pt"][0]
        height_px = out["page_size_pt"][1]
    else:
        img, rendered_dpi = _page_image(doc, idx, is_pdf, s)
        processed, applied = preprocess(img, s)
        s, engine_name = _for_this_page(s, engine_name, applied)
        out["notes"] = applied.pop("notes")
        tables = applied.pop("tables", [])
        ocr_started = time.perf_counter()
        res = _read(processed, s, engine_name, tables)
        res["ocr_ms"] = int((time.perf_counter() - ocr_started) * 1000)

        confs = [
            w["confidence"]
            for b in res["blocks"] for l in b["lines"] for w in l["words"]
        ]
        out.update(
            {
                "source": "ocr",
                "engine": engine_name,
                "engine_detail": res.get("engine_detail"),
                "text": res["text"],
                "blocks": res["blocks"],
                "mean_confidence": round(sum(confs) / len(confs), 1) if confs else 0.0,
                "min_confidence_seen": round(min(confs), 1) if confs else None,
                "dropped_low_confidence": res.get("dropped_low_confidence", 0),
                "preprocessing": applied,
                "dpi": rendered_dpi,
                "coordinate_space": "pixels",
                "ocr_ms": res["ocr_ms"],
            }
        )
        if applied.get("orientation"):
            out["orientation"] = applied.pop("orientation")
        if res.get("hocr"):
            out["hocr"] = res["hocr"]

        width_px, height_px = processed.size
        if s.include_images:
            out["preview"] = _preview_data_url(processed, s.preview_width)

    out["width"] = width_px
    out["height"] = height_px
    out["coordinate_units"] = "points" if pdf_units else "pixels"

    words = [w for b in out["blocks"] for l in b["lines"] for w in l["words"]]
    lines = [l for b in out["blocks"] for l in b["lines"]]
    conf_values = [w["confidence"] for w in words]
    out["counts"] = {
        "blocks": len(out["blocks"]),
        "lines": len(lines),
        "words": len(words),
        "characters": len(out["text"]),
    }
    out["confidence_histogram"] = _histogram(conf_values)
    out["low_confidence_words"] = sorted(
        [
            {"text": w["text"], "confidence": w["confidence"], "bbox": w["bbox"]}
            for w in words if w["confidence"] < 70
        ],
        key=lambda w: w["confidence"],
    )[:50]
    return out


def _histogram(confs: list[float]) -> dict[str, int]:
    buckets = {"0-49": 0, "50-69": 0, "70-84": 0, "85-94": 0, "95-100": 0}
    for c in confs:
        if c < 50:
            buckets["0-49"] += 1
        elif c < 70:
            buckets["50-69"] += 1
        elif c < 85:
            buckets["70-84"] += 1
        elif c < 95:
            buckets["85-94"] += 1
        else:
            buckets["95-100"] += 1
    return buckets


def _preview_data_url(img, max_width: int) -> str:
    """Downscaled JPEG of the *preprocessed* page, so the UI can draw the OCR
    boxes over exactly the image the engine saw."""
    try:
        preview = img.convert("RGB")
        if preview.width > max_width:
            ratio = max_width / preview.width
            preview = preview.resize(
                (max_width, max(1, int(preview.height * ratio))), Image.LANCZOS
            )
        buf = io.BytesIO()
        preview.save(buf, format="JPEG", quality=72, optimize=True)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return ""


def _summarize(pages, s: Settings, engine_name, filename, started) -> dict[str, Any]:
    ok_pages = [p for p in pages if not p.get("error")]
    all_words = [
        w for p in ok_pages for b in p.get("blocks", [])
        for l in b["lines"] for w in l["words"]
    ]
    confs = [w["confidence"] for w in all_words]
    sources = {p.get("source") for p in ok_pages}
    if sources == {"digital"}:
        doc_source = "digital"
    elif sources == {"ocr"}:
        doc_source = "scanned"
    elif sources:
        doc_source = "mixed"
    else:
        doc_source = "unknown"

    text = "\n\n".join(p.get("text", "") for p in ok_pages)
    return {
        "filename": filename,
        "engine": engine_name,
        "source": doc_source,
        "pages_processed": len(pages),
        "pages_failed": len(pages) - len(ok_pages),
        "digital_pages": sum(1 for p in ok_pages if p.get("source") == "digital"),
        "ocr_pages": sum(1 for p in ok_pages if p.get("source") == "ocr"),
        "word_count": len(all_words),
        "character_count": len(text),
        "line_count": sum(p.get("counts", {}).get("lines", 0) for p in ok_pages),
        "block_count": sum(p.get("counts", {}).get("blocks", 0) for p in ok_pages),
        "mean_confidence": round(sum(confs) / len(confs), 1) if confs else None,
        "confidence_histogram": _histogram(confs),
        "low_confidence_ratio": (
            round(sum(1 for c in confs if c < 70) / len(confs), 3) if confs else None
        ),
        "languages": s.languages,
        "settings": s.to_dict(),
        "duration_ms": int((time.perf_counter() - started) * 1000),
    }


def process(path: str, filename: str = "", settings=None) -> dict[str, Any]:
    """Non-streaming wrapper — collects the stream into one result dict."""
    meta, pages, doc, text = {}, [], {}, ""
    for evt in process_stream(path, filename, settings):
        if evt["type"] == "meta":
            meta = evt
        elif evt["type"] == "page":
            pages.append(evt["page"])
        elif evt["type"] == "done":
            doc, text = evt["document"], evt["text"]
        elif evt["type"] == "error":
            raise RuntimeError(evt["message"])
    return {"meta": meta, "document": doc, "pages": pages, "text": text}


# ----------------------------------------------------------------------------
# Searchable-PDF export: the original pages with an invisible text layer.
# ----------------------------------------------------------------------------


def searchable_pdf(path: str, filename: str = "", settings=None) -> bytes:
    """Return a PDF whose pages carry a selectable/searchable text layer.

    Digital pages already have one, so they're copied untouched; scanned pages
    are OCR'd and Tesseract's own text-layer PDF is spliced in.
    """
    if pytesseract is None or not _tesseract_status().get("ok"):
        raise RuntimeError(
            "Searchable-PDF export needs Tesseract. Install it, or download the "
            "JSON/text output instead."
        )
    if fitz is None:
        raise RuntimeError("PyMuPDF is required for PDF export.")

    s = Settings(settings)
    out = fitz.open()
    src, is_pdf, total = _open_document(path, filename)
    try:
        for idx in _page_range(s.pages, total):
            if is_pdf and s.mode != "ocr":
                digital = _digital_text(src[idx])
                if len(digital["text"]) >= 12 and not _is_scan_with_a_caption(src[idx], digital):
                    out.insert_pdf(src, from_page=idx, to_page=idx)
                    continue
            processed, applied = preprocess(_page_image(src, idx, is_pdf, s)[0], s)
            page_s, _ = _for_this_page(s, "tesseract", applied)
            pdf_bytes = pytesseract.image_to_pdf_or_hocr(
                processed, lang=page_s.tesseract_langs(),
                config=page_s.tesseract_config(), extension="pdf",
            )
            with fitz.open("pdf", pdf_bytes) as one:
                out.insert_pdf(one)
    finally:
        src.close()

    data = out.tobytes(deflate=True)
    out.close()
    return data
