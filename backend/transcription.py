"""
Transcription via faster-whisper (fully offline after first model download).

Models are loaded lazily on first use and cached for the lifetime of the
process, keyed by size. Several sizes can be held at once so the UI can offer
a per-job choice:

    small  — fast, ~2 GB RAM, good
    medium — balanced, ~4 GB RAM, very good   (default for English)
    large  — best, ~6-8 GB RAM, slower        (default for Tamil)

"large" maps to Whisper "large-v3".

Tamil accuracy notes
--------------------
Whisper does noticeably better on Tamil when given a short Tamil-language
"initial_prompt" (it primes the decoder to expect Tamil script) and when the
decoder isn't allowed to fall back to noisy guesses. We set both below.
"""

import os
import threading
from pathlib import Path

from faster_whisper import WhisperModel, decode_audio
from faster_whisper.vad import VadOptions

import indic_conformer
import indic_transcribe_local
import tanglish

DEVICE = os.environ.get("WHISPER_DEVICE", "cpu")
# int8 keeps memory low and is fastest on CPU; use "float16" on GPU.
COMPUTE_TYPE = os.environ.get("WHISPER_COMPUTE", "int8")
# beam_size 5 = most accurate; 1 = fastest (greedy). 5 helps Tamil accuracy.
BEAM_SIZE = int(os.environ.get("WHISPER_BEAM_SIZE", "5"))

# Voice-activity detection. Counter-intuitively this must stay ON: with VAD on,
# faster-whisper force-decodes the speech regions it finds; with VAD off it
# leans on Whisper's internal "no-speech" check, which on quiet phone/WhatsApp
# recordings wrongly judges whole 30s windows as silence and drops everything
# (empty transcript). The earlier truncation came from VAD being too STRICT,
# so we run it with a LOW, sensitive threshold (catches quiet speech) plus
# padding so words at region edges aren't clipped.
#   VAD_FILTER=0          -> disable VAD entirely (rarely wanted)
#   VAD_THRESHOLD=0.1..0.5 -> lower = catches quieter speech (default 0.2)
VAD_FILTER = os.environ.get("VAD_FILTER", "1").lower() in ("1", "true", "yes", "on")
VAD_THRESHOLD = float(os.environ.get("VAD_THRESHOLD", "0.2"))

# Friendly UI name -> actual faster-whisper model id.
MODEL_ALIASES = {
    "small": "small",
    "medium": "medium",
    "large": "large-v3",
}

# Extra local models. These live in backend/models/ (never committed) and are
# only ever read from disk: if the folder is missing the model is reported as
# unavailable instead of being looked up online.
MODELS_DIR = Path(__file__).resolve().parent / "models"
WHISPER_TAMIL_DIR = MODELS_DIR / "whisper-tamil-large-v2"
WHISPER_TAMIL_PIECE_S = 10.0

# Set up here for Tamil alone. They always write Tamil, whatever is said.
TAMIL_ONLY_MODELS = {"whisper-tamil", "indic-conformer"}

MODEL_CHOICES = (*MODEL_ALIASES, "whisper-tamil", "indic-conformer",
                 "indic-transcribe")


def model_status() -> list[dict]:
    """What the UI's model dropdown can offer on this machine."""
    out = [{"id": m, "available": True, "reason": None} for m in MODEL_ALIASES]
    ready = (WHISPER_TAMIL_DIR / "model.bin").is_file()
    out.append({"id": "whisper-tamil", "available": ready,
                "reason": None if ready else "not downloaded"})
    ready = indic_conformer.is_downloaded()
    out.append({"id": "indic-conformer", "available": ready,
                "reason": None if ready else "not downloaded"})
    ready = indic_transcribe_local.is_downloaded()
    out.append({"id": "indic-transcribe", "available": ready,
                "reason": None if ready else "not downloaded"})
    return out


def check_choice(requested: str, language: str | None) -> str | None:
    """Return a readable problem with this model + language, or None."""
    if requested not in MODEL_CHOICES:
        return f"model must be 'auto' or one of: {', '.join(MODEL_CHOICES)}."
    status = next(m for m in model_status() if m["id"] == requested)
    if not status["available"]:
        return f"The model '{requested}' is not ready: {status['reason']}."
    if language == "en" and requested in TAMIL_ONLY_MODELS:
        return "This model only writes Tamil. Choose Whisper small, medium or large-v3 for English."
    return None

# Default model when "Auto" is chosen. Large for every language for best
# accuracy (Tamil, English, and code-mixed all default to Large).
DEFAULT_MODEL_BY_LANG = {"ta": "large", "en": "large", "mix": "large", None: "large"}

# Optional override: set WHISPER_MODEL in config.env to change the Auto default
# (e.g. "medium" on a lower-RAM machine).
ENV_DEFAULT = os.environ.get("WHISPER_MODEL", "large")
if ENV_DEFAULT in MODEL_ALIASES:
    for _k in DEFAULT_MODEL_BY_LANG:
        DEFAULT_MODEL_BY_LANG[_k] = ENV_DEFAULT

# Exposed for /api/health.
MODEL_SIZE = ENV_DEFAULT

# A short Tamil prime sentence ("This is a Tamil recording. Please write in
# Tamil.") — nudges Whisper toward Tamil script output.
TAMIL_INITIAL_PROMPT = "இது ஒரு தமிழ் ஒலிப்பதிவு. தயவுசெய்து தமிழில் எழுதுங்கள்."

# style="colloquial": Whisper learned Tamil mostly from written text, so it
# "corrects" spoken forms into formal written Tamil (போறேன் -> போகிறேன்,
# அவங்க -> அவர்கள், இருக்கு -> இருக்கிறது). A primer written in everyday
# spoken Tamil steers the decoder to spell what was actually said instead.
#
# It is passed via `hotwords`, NOT `initial_prompt`: with
# condition_on_previous_text=False faster-whisper drops the initial_prompt
# after the first 30 s window, whereas hotwords are re-sent with every window.
# Budget: hotwords are capped at 223 tokens; this primer is ~111, leaving room
# for user hotwords (which are appended after it).
COLLOQUIAL_TAMIL_PRIMER = (
    "சரி, என்ன பண்றீங்க? நான் இப்போ வீட்டுக்கு போறேன். அவங்க வந்துட்டாங்களா? "
    "இல்லன்னா நாளைக்கு பாக்கலாம். அது ரொம்ப நல்லா இருக்கு, தெரியுமா?"
)
# Code-mixed variant (~77 tokens): English words stay in Latin script.
COLLOQUIAL_MIX_PRIMER = (
    "சரி, அந்த meeting எப்போ? நான் office-க்கு போறேன். அவங்க already "
    "வந்துட்டாங்க. அது ரொம்ப nice-ஆ இருக்கு, தெரியுமா?"
)

_models: dict = {}
_models_lock = threading.Lock()


def resolve_model(requested: str | None, language: str | None) -> str:
    """Decide which model size to use.

    requested: "small" | "medium" | "large" | "auto"/None
    language:  "ta" | "en" | None (auto-detect)
    """
    if requested and requested in MODEL_CHOICES:
        return requested
    # auto: pick by language
    return DEFAULT_MODEL_BY_LANG.get(language, DEFAULT_MODEL_BY_LANG[None])


def get_model(size: str = "medium"):
    """Lazily load and cache a model by name (thread-safe)."""
    if size in ("indic-conformer", "indic-transcribe"):
        with _models_lock:
            if size not in _models:
                _models[size] = (
                    indic_conformer.IndicConformer() if size == "indic-conformer"
                    else indic_transcribe_local.IndicTranscribeLocal()
                )
            return _models[size]
    if size == "whisper-tamil":
        source = str(WHISPER_TAMIL_DIR)
        if not (WHISPER_TAMIL_DIR / "model.bin").is_file():
            raise RuntimeError("The Tamil Whisper model is not downloaded.")
    else:
        size = size if size in MODEL_ALIASES else "medium"
        source = MODEL_ALIASES[size]
    model = _models.get(size)
    if model is None:
        with _models_lock:
            model = _models.get(size)
            if model is None:
                model = WhisperModel(
                    source, device=DEVICE, compute_type=COMPUTE_TYPE
                )
                _models[size] = model
    return model


def is_loaded() -> bool:
    return bool(_models)


def transcribe_stream(
    path: str,
    language: str | None = None,
    model: str | None = None,
    hotwords: str | None = None,
    style: str = "formal",
):
    """
    Transcribe an audio file, yielding events as work progresses so the
    client can show the transcript appearing live instead of staring at a
    blank spinner.

    style: "formal" (default, written Tamil) or "colloquial" (spoken Tamil
    as actually said: போறேன், அவங்க, இருக்கு ...). Only affects Tamil and
    code-mixed audio.

    Yields dicts:
        {"type": "meta", "language", "language_probability", "duration", "model"}
        {"type": "segment", "start", "end", "text", "tanglish"}   (repeated)
        {"type": "done", "text", "tanglish"}                       (final)
    """
    size = resolve_model(model, language)
    whisper = get_model(size)
    if size in TAMIL_ONLY_MODELS:
        language = "ta"
    if size == "whisper-tamil":
        yield from _whisper_tamil_stream(path, whisper, hotwords)
        return
    if size == "indic-conformer":
        yield from _conformer_stream(path, whisper)
        return
    if size == "indic-transcribe":
        yield from _indic_transcribe_stream(path, whisper, language)
        return

    # "mix" = code-switched Tamil + English. Detect language per segment so a
    # stretch of English and a stretch of Tamil each come out in their own
    # language, instead of the whole file being forced into one.
    code_mixed = language == "mix"
    decode_language = None if language in ("mix", "auto", None) else language
    colloquial = style == "colloquial"

    # The colloquial primer is Tamil, so it must only be applied to Tamil
    # audio. On auto-detect, find the language first (same VAD'd audio
    # Whisper would use) and lock it in if it's Tamil.
    audio_input = path
    detected_prob = None
    if colloquial and decode_language is None and not code_mixed:
        audio_input = decode_audio(path, sampling_rate=whisper.feature_extractor.sampling_rate)
        vad_kw = {}
        if VAD_FILTER:
            vad_kw = dict(
                vad_filter=True,
                vad_parameters=VadOptions(threshold=VAD_THRESHOLD, speech_pad_ms=400),
            )
        detected, detected_prob, _ = whisper.detect_language(audio_input, **vad_kw)
        if detected == "ta":
            decode_language = "ta"

    # Decoding settings tuned for *complete*, robust transcription:
    #   - condition_on_previous_text=False: stops the decoder from getting
    #     stuck / quitting early or looping when one window goes wrong.
    #   - full temperature fallback: standard Whisper schedule, retries hotter
    #     when a window is low-confidence instead of giving up.
    #   - sensitive VAD (low threshold + padding) so quiet speech is captured
    #     rather than dropped, while still avoiding the empty-output failure
    #     mode that happens with VAD fully off on quiet recordings.
    kwargs = dict(
        language=decode_language,
        beam_size=BEAM_SIZE,
        condition_on_previous_text=False,
        temperature=[0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
        # Don't throw away quiet / low-confidence / accented speech. On phone
        # recordings the defaults (no_speech 0.6, log_prob -1.0, compression
        # 2.4) discard whole segments, yielding an empty transcript even though
        # the audio decoded. These relaxed values keep the text.
        no_speech_threshold=0.92,
        log_prob_threshold=None,            # never drop on low confidence
        compression_ratio_threshold=4.0,    # tolerate repetitive speech
    )
    if code_mixed:
        kwargs["multilingual"] = True       # per-segment language detection
    if VAD_FILTER:
        kwargs["vad_filter"] = True
        kwargs["vad_parameters"] = {
            "threshold": VAD_THRESHOLD,
            "min_silence_duration_ms": 700,
            "speech_pad_ms": 400,
        }
    # Bias spelling toward user-supplied key terms (names, clinical English
    # words, etc.) — helps both loanwords and proper nouns.
    user_hotwords = hotwords.strip() if hotwords and hotwords.strip() else ""

    if colloquial and (decode_language == "ta" or code_mixed):
        # Spoken-style primer on every window; no formal initial_prompt.
        primer = COLLOQUIAL_MIX_PRIMER if code_mixed else COLLOQUIAL_TAMIL_PRIMER
        kwargs["hotwords"] = f"{primer} {user_hotwords}".strip()
    else:
        # Apply the Tamil prompt only when forcing Tamil, so English / mixed
        # audio isn't biased toward Tamil script.
        if decode_language == "ta":
            kwargs["initial_prompt"] = TAMIL_INITIAL_PROMPT
        if user_hotwords:
            kwargs["hotwords"] = user_hotwords
    kwargs["language"] = decode_language

    segments_iter, info = whisper.transcribe(audio_input, **kwargs)

    yield {
        "type": "meta",
        "language": info.language,
        "language_probability": round(
            detected_prob if detected_prob is not None else info.language_probability, 3
        ),
        "duration": round(info.duration, 2),
        "model": size,
    }

    parts = []
    tanglish_parts = []
    for seg in segments_iter:
        text = seg.text.strip()
        parts.append(text)
        rom = tanglish.to_tanglish(text) if tanglish.has_tamil(text) else ""
        if rom:
            tanglish_parts.append(rom)
        yield {
            "type": "segment",
            "start": round(seg.start, 2),
            "end": round(seg.end, 2),
            "text": text,
            "tanglish": rom,
        }

    full_text = " ".join(parts)
    full_tanglish = " ".join(tanglish_parts).strip()
    # If detection found Tamil but per-segment didn't trigger, romanize whole.
    if not full_tanglish and tanglish.has_tamil(full_text):
        full_tanglish = tanglish.to_tanglish(full_text)

    yield {"type": "done", "text": full_text, "tanglish": full_tanglish}


def _whisper_tamil_stream(path: str, model, hotwords: str | None):
    """Tamil Whisper version of transcribe_stream: same events, Tamil only.

    This fine-tune drops speech when it is given Whisper's usual 30 s windows
    (80 words on a 68 s test recording, against 115 in pieces of up to 10 s),
    so the audio is cut at pauses into short pieces first.
    """
    audio = decode_audio(path, sampling_rate=16000)
    hot = hotwords.strip() if hotwords and hotwords.strip() else None

    def pieces():
        for start, end in indic_conformer.speech_chunks(
                audio, VAD_THRESHOLD, WHISPER_TAMIL_PIECE_S):
            segs, _ = model.transcribe(
                audio[start:end], language="ta", beam_size=BEAM_SIZE,
                condition_on_previous_text=False, without_timestamps=True,
                temperature=[0.0, 0.2, 0.4], compression_ratio_threshold=2.4,
                log_prob_threshold=None, no_speech_threshold=None,
                vad_filter=False, hotwords=hot)
            yield start, end, " ".join(x.text.strip() for x in segs).strip()

    yield from _piece_events("whisper-tamil", "ta", 1.0, audio, pieces())


def _conformer_stream(path: str, model):
    """IndicConformer version of transcribe_stream: same events, Tamil only."""
    audio = decode_audio(path, sampling_rate=indic_conformer.SAMPLE_RATE)
    pieces = (
        (start, end, model.transcribe(audio[start:end]))
        for start, end in indic_conformer.speech_chunks(audio, VAD_THRESHOLD)
    )
    yield from _piece_events("indic-conformer", "ta", 1.0, audio, pieces)


def _indic_transcribe_stream(path: str, model, language: str | None):
    """Indic-Transcribe version of transcribe_stream: same events."""
    audio = decode_audio(path, sampling_rate=indic_transcribe_local.SAMPLE_RATE)
    prob = 1.0
    if language == "mix":
        language = "ta"  # it writes one script; mixed speech is heard as Tamil
    elif language not in indic_transcribe_local.LANGS:
        language, prob = model.identify(audio)
    yield from _piece_events("indic-transcribe", language, prob, audio,
                             model.pieces(audio, language, VAD_THRESHOLD))


def _piece_events(name, language, prob, audio, pieces, rate=16000):
    """Turn (start sample, end sample, text) pieces into the stream's events."""
    yield {
        "type": "meta",
        "language": language,
        "language_probability": round(prob, 3),
        "duration": round(len(audio) / rate, 2),
        "model": name,
    }
    parts, rom_parts = [], []
    for start, end, text in pieces:
        if not text:
            continue
        rom = tanglish.to_tanglish(text) if tanglish.has_tamil(text) else ""
        parts.append(text)
        if rom:
            rom_parts.append(rom)
        yield {
            "type": "segment",
            "start": round(start / rate, 2),
            "end": round(end / rate, 2),
            "text": text,
            "tanglish": rom,
        }
    yield {"type": "done", "text": " ".join(parts), "tanglish": " ".join(rom_parts)}


def transcribe_file(
    path: str,
    language: str | None = None,
    model: str | None = None,
    hotwords: str | None = None,
    style: str = "formal",
) -> dict:
    """Non-streaming convenience wrapper (used by tests/scripts)."""
    meta, segments, text, tang = {}, [], "", ""
    for evt in transcribe_stream(
        path, language=language, model=model, hotwords=hotwords, style=style
    ):
        if evt["type"] == "meta":
            meta = evt
        elif evt["type"] == "segment":
            segments.append(
                {
                    "start": evt["start"],
                    "end": evt["end"],
                    "text": evt["text"],
                    "tanglish": evt.get("tanglish", ""),
                }
            )
        elif evt["type"] == "done":
            text = evt["text"]
            tang = evt.get("tanglish", "")

    return {
        "language": meta.get("language"),
        "language_probability": meta.get("language_probability"),
        "duration": meta.get("duration"),
        "model": meta.get("model"),
        "text": text,
        "tanglish": tang,
        "segments": segments,
    }
