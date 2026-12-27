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
Choosing Tamil already makes Whisper write Tamil script. Don't add an
"initial_prompt" that tells it to: on some recordings it returned that sentence
as the whole transcript, in place of what was said.
"""

import os
import re
import threading

from faster_whisper import WhisperModel
from faster_whisper.vad import VadOptions

import indic_conformer
import indic_conformer_ta
import indic_transcribe_local
import long_sounds
import marks
import media
import places
import speakers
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
MODELS_DIR = places.MODELS
WHISPER_TAMIL_DIR = MODELS_DIR / "whisper-tamil-large-v2"
WHISPER_TAMIL_PIECE_S = 10.0
WHISPER_VERBATIM_DIR = MODELS_DIR / "whisper-verbatim-en"
CONVERTED = {"whisper-tamil": WHISPER_TAMIL_DIR, "whisper-verbatim": WHISPER_VERBATIM_DIR}

# Set up here for Tamil alone. They always write Tamil, whatever is said.
TAMIL_ONLY_MODELS = {"whisper-tamil", "indic-conformer", "indic-conformer-ta"}

MODEL_CHOICES = (*MODEL_ALIASES, "whisper-verbatim", "whisper-tamil", "indic-conformer-ta",
                 "indic-conformer", "indic-transcribe")

# What Auto uses for Tamil: the first one installed. Whisper is last because it
# turns informal Tamil into formal Tamil. On phone calls it also wrote words that
# nobody said, and it left out the Tamil around an English sentence.
AUTO_TAMIL = ("indic-conformer-ta", "indic-transcribe", "indic-conformer")
# What it uses for verbatim English. Whisper leaves out nearly every "uh" and repeated sound.
VERBATIM_ENGLISH = ("whisper-verbatim",)

# Verbatim transcripts show silences at least this long, and start a new line
# after the longer ones.
PAUSE_S = float(os.environ.get("PAUSE_SECONDS", "0.5"))
NEW_LINE_PAUSE_S = 1.0

# Lines longer than this are divided where the speaker paused most.
LONG_LINE_S = 8.0

# A word is marked as doubtful when the model was less sure of it than this. On 40
# clips of Tamil dialects that was one word in five, and 81% of those differed from
# what a person had written. For slurred English it was also one in five, 56% wrong.
DOUBT = {"indic-conformer-ta": 0.52}
DOUBT_WHISPER = 0.84

# To find the language, Auto listens to this many pieces of this length at most.
LANGUAGE_PIECES = 6
LANGUAGE_PIECE_S = 8.0


def _whisper_source(size: str) -> str | None:
    """Where this size of Whisper is: a folder, or else the name to look it up by, which
    the installed version never does."""
    folder = MODELS_DIR / f"whisper-{size}"
    if (folder / "model.bin").is_file():
        return str(folder)
    return None if places.INSTALLED else MODEL_ALIASES[size]


def model_status() -> list[dict]:
    """What the UI's model dropdown can offer on this machine."""
    out = [{"id": m, "available": bool(_whisper_source(m)),
            "reason": None if _whisper_source(m) else "not downloaded"} for m in MODEL_ALIASES]
    for name, folder in CONVERTED.items():
        ready = (folder / "model.bin").is_file()
        out.append({"id": name, "available": ready,
                    "reason": None if ready else "not downloaded"})
    ready = indic_conformer_ta.is_downloaded()
    out.append({"id": "indic-conformer-ta", "available": ready,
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
    if language in ("ta", "mix") and requested == "whisper-verbatim":
        return "This model only writes English. For Tamil, choose Auto."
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
    # auto: pick by language, or the best one that is here
    wanted = DEFAULT_MODEL_BY_LANG.get(language, DEFAULT_MODEL_BY_LANG[None])
    return next((m for m in (wanted, "large", "medium", "small") if _whisper_source(m)), wanted)


def get_model(size: str = "medium"):
    """Lazily load and cache a model by name (thread-safe)."""
    other = {"indic-conformer": indic_conformer.IndicConformer,
             "indic-conformer-ta": indic_conformer_ta.IndicConformerTamil,
             "indic-transcribe": indic_transcribe_local.IndicTranscribeLocal}
    if size in other:
        with _models_lock:
            if size not in _models:
                _models[size] = other[size]()
            return _models[size]
    if size in CONVERTED:
        source = str(CONVERTED[size])
        if not (CONVERTED[size] / "model.bin").is_file():
            raise RuntimeError(f"The model {size} is not downloaded.")
    else:
        size = size if size in MODEL_ALIASES else "medium"
        source = _whisper_source(size)
        if not source:
            raise RuntimeError(f"Whisper {size} is not downloaded.")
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
    parts: list | None = None,
    verbatim: bool = False,
    people: int = 1,
):
    """
    Transcribe an audio file, yielding events as work progresses so the
    client can show the transcript appearing live instead of staring at a
    blank spinner.

    style: "formal" (default, written Tamil) or "colloquial" (spoken Tamil
    as actually said: போறேன், அவங்க, இருக்கு ...). Only affects Tamil and
    code-mixed audio.

    parts: transcribe only these, joined as one recording (see media.load_audio).
    The times in the events count within the joined recording.

    verbatim: keep to what was said. Auto then uses its own model for English, and
    pauses are shown with their length in seconds, such as (2.4).

    people: how many speak, 1 to 3, or 0 if not known. Unless it is 1, each line
    has one speaker and starts with a label such as "S1: ".

    Yields dicts:
        {"type": "meta", "language", "language_probability", "duration", "model"}
        {"type": "segment", "start", "end", "text", "tanglish", "doubt"}   (repeated)
          doubt: the words in the text that the model was unsure of
        {"type": "done", "text", "tanglish"}                       (final)
    """
    audio_input = media.load_audio(path, parts)
    if model in (None, "auto"):
        model, language = _auto_choice(audio_input, language, verbatim)
    size = resolve_model(model, language)
    whisper = get_model(size)
    spoken = speakers.turns(audio_input, people) if people != 1 else []
    if size == "indic-conformer-ta":
        yield from _conformer_ta_stream(audio_input, whisper, parts, verbatim, spoken)
        return
    pauses = find_pauses(audio_input, parts) if verbatim else []
    if size in TAMIL_ONLY_MODELS:
        language = "ta"
    if size == "whisper-verbatim":
        language = "en"
    if size == "whisper-tamil":
        yield from _whisper_tamil_stream(audio_input, whisper, hotwords, pauses, spoken)
        return
    if size == "indic-conformer":
        yield from _conformer_stream(audio_input, whisper, pauses, spoken)
        return
    if size == "indic-transcribe":
        yield from _indic_transcribe_stream(audio_input, whisper, language, pauses, spoken)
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
    detected_prob = None
    if colloquial and decode_language is None and not code_mixed:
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
        # Spoken-style primer on every window.
        primer = COLLOQUIAL_MIX_PRIMER if code_mixed else COLLOQUIAL_TAMIL_PRIMER
        kwargs["hotwords"] = f"{primer} {user_hotwords}".strip()
    elif user_hotwords:
        kwargs["hotwords"] = user_hotwords
    kwargs["language"] = decode_language
    if verbatim or spoken:
        kwargs["word_timestamps"] = True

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
    left = list(pauses)
    for seg in segments_iter:
        text = seg.text.strip()
        if not text:
            continue
        # Verbatim Whisper writes everything in capitals.
        small = (lambda t: re.sub(r"\bi\b", "I", t.lower())) if size == "whisper-verbatim" else str
        words = _whole_words(seg.words or [], small)
        if verbatim and words:
            words = _mark_long_sounds(audio_input, seg.start, seg.end, words,
                                      tanglish.has_tamil(text))
        for start, end, who, said in _short_lines(_by_speaker(seg.start, seg.end, words, spoken)):
            line = (_mark_words(said, left) if said else "") or small(text)
            line = speakers.label(who) + line
            parts.append(line)
            rom = tanglish.to_tanglish(line) if tanglish.has_tamil(line) else ""
            if rom:
                tanglish_parts.append(rom)
            yield {
                "type": "segment",
                "start": round(start, 2),
                "end": round(end, 2),
                "text": line,
                "tanglish": rom,
                "doubt": _doubtful(said, DOUBT_WHISPER),
            }

    between = "\n" if spoken else " "
    full_text = between.join(parts)
    full_tanglish = between.join(tanglish_parts).strip()
    # If detection found Tamil but per-segment didn't trigger, romanize whole.
    if not full_tanglish and tanglish.has_tamil(full_text):
        full_tanglish = tanglish.to_tanglish(full_text)

    yield {"type": "done", "text": full_text, "tanglish": full_tanglish}


def _only_english(audio) -> bool:
    """Whether pieces from all over the recording are English. One in Tamil is
    enough for the Tamil model: it writes the English too, in Tamil letters, but an
    English model leaves the Tamil out."""
    chunks = indic_conformer.speech_chunks(audio, VAD_THRESHOLD, LANGUAGE_PIECE_S)
    chunks = [c for c in chunks if c[1] - c[0] >= 2 * 16000] or chunks
    if len(chunks) > LANGUAGE_PIECES:
        chunks = [chunks[round(i * (len(chunks) - 1) / (LANGUAGE_PIECES - 1))]
                  for i in range(LANGUAGE_PIECES)]
    model = get_model(resolve_model(None, None))
    for start, end in chunks:
        # Only these two are on offer, so a guess of, say, Malayalam means Tamil.
        odds = dict(model.detect_language(audio[start:end])[2])
        if odds.get("ta", 0) >= odds.get("en", 0):
            return False
    return True


def _auto_choice(audio, language: str | None, verbatim: bool) -> tuple[str | None, str]:
    """(model, language) for Auto. None leaves the model to resolve_model."""
    if language is None:
        language = "en" if _only_english(audio) else "ta"
    ready = {m["id"] for m in model_status() if m["available"]}
    wanted = AUTO_TAMIL if language != "en" else VERBATIM_ENGLISH if verbatim else ()
    return next((m for m in wanted if m in ready), None), language


def _tamil_words(audio) -> list[tuple[float, str]]:
    """(seconds, word) for the whole recording, from the small Tamil model."""
    model = get_model("indic-conformer-ta")
    return [(start / 16000 + at, word)
            for start, end in indic_conformer.speech_chunks(audio, VAD_THRESHOLD)
            for at, word in model.words(audio[start:end])]


def find_pauses(audio, parts: list | None = None,
                words: list | None = None) -> list[tuple[float, float]]:
    """(start, end) in seconds of each silence of PAUSE_S or more between speech.

    The voice detector takes some quiet speech for silence. So a silence counts
    only if the small Tamil model hears no word in it (it also notices English).
    Without that model the detector is set to report only the clearest silences.

    A silence where two kept parts of the recording were joined is left out,
    because its length says nothing about the speaker."""
    from faster_whisper.vad import get_speech_timestamps

    checked = words is not None or indic_conformer_ta.is_downloaded()
    speech = get_speech_timestamps(audio, VadOptions(
        threshold=0.5 if checked else 0.2,
        min_silence_duration_ms=int(PAUSE_S * 1000), speech_pad_ms=0))
    gaps = [(a["end"] / 16000, b["start"] / 16000) for a, b in zip(speech, speech[1:])]
    gaps = [(a, b) for a, b in gaps if b - a >= PAUSE_S]
    if gaps and checked:
        words = _tamil_words(audio) if words is None else words
        gaps = [(a, b) for a, b in gaps
                if not any(a + 0.15 < at < b - 0.15 for at, _ in words)]
    joins, at = [], 0.0
    for start, end in (parts or [])[:-1]:
        at += end - start
        joins.append(at)
    return [(a, b) for a, b in gaps if not any(a <= j <= b for j in joins)]


def _mark_words(words: list, left: list) -> str:
    """The words as one text, with the pauses that come before each of them.
    Takes the pauses it has used out of `left`."""
    text = ""
    for at, word in words:
        while left and sum(left[0]) / 2 <= at:
            a, b = left.pop(0)
            text = f"{text.rstrip()} {marks.pause(b - a)} "
        text += word
    return " ".join(text.split())


def _by_speaker(start: float, end: float, words: list, spoken: list):
    """One line of words as (start, end, speaker, words), cut where the speaker
    changes. Whole, and without a speaker, if nobody asked for speakers."""
    if not spoken or not words:
        yield start, end, speakers.at((start + end) / 2, spoken), words
        return
    said, who = [], speakers.at(words[0][0], spoken)
    for at, word in words:
        now = speakers.at(at, spoken)
        if said and now != who:
            yield start, at, who, said
            start, said = at, []
        who = now
        said.append((at, word))
    yield start, end, who, said


def _whole_words(found, spell) -> list[tuple[float, marks.Word]]:
    """Whisper's words as (seconds, marks.Word). It gives "don't" as " don" and "'t"."""
    words = []
    for w in found:
        text, start, sure = w.word, w.start, w.probability
        if words and text[:1].strip():
            start, before = words.pop()
            text, sure = before + text, min(before.sure, sure)
        words.append((start, marks.Word(text, w.end, sure)))
    return [(at, marks.Word(spell(w), w.end, w.sure)) for at, w in words]


def _short_lines(lines):
    """The same (start, end, speaker, words), with long lines divided between words:
    where the speaker paused longest, or after a sentence."""
    for start, end, who, words in lines:
        best = None
        if end - start > LONG_LINE_S:
            for i in range(1, len(words)):
                before, (at, _) = words[i - 1], words[i]
                ended = min(at, getattr(before[1], "end", at))
                if min(ended - start, end - at) < 2.5:
                    continue
                gap = at - ended + (0.5 if before[1].rstrip()[-1:] in ".?!" else 0)
                if best is None or gap > best[0]:
                    best = gap, i, ended, at
        if best is None:
            yield start, end, who, words
            continue
        _, i, ended, at = best
        yield from _short_lines([(start, ended, who, words[:i]), (at, end, who, words[i:])])


def _mark_long_sounds(audio, start: float, end: float, words: list, tamil: bool) -> list:
    """The words of this stretch, with :: in those where a sound was held."""
    sounds = long_sounds.find(audio[int(start * 16000):int(end * 16000)],
                              long_sounds.LEAST_TAMIL_S if tamil else long_sounds.LEAST_S)
    return long_sounds.mark(words, [(start + a, start + b, hiss) for a, b, hiss in sounds])


def _doubtful(words: list, least: float) -> list[str]:
    return [w.strip() for _, w in words
            if getattr(w, "sure", None) is not None and w.sure < least and w.strip()]


def _marked_pieces(audio, chunks, pauses, transcribe, spoken=()):
    """Pieces for _piece_events from a model that gives no word times: each chunk
    is cut in the middle of its pauses, and where the speaker changes, so no sound
    is left out."""
    cuts = sorted([((a + b) / 2, marks.pause(b - a)) for a, b in pauses]
                  + [(at, "") for at in speakers.changes(spoken)])
    waiting = ""
    for start, end in chunks:
        here = []
        while cuts and cuts[0][0] * 16000 < end:
            here.append(cuts.pop(0))
        for at, mark in [*here, (None, "")]:
            stop = end if at is None else min(end, max(start, int(at * 16000)))
            if stop - start <= 1600 and at is not None and not mark:
                continue  # too short to be a turn: it stays with the next piece
            text = transcribe(audio[start:stop]) if stop - start > 1600 else ""
            if text:
                who = speakers.at((start + stop) / 32000, spoken)
                yield start, stop, speakers.label(who) + f"{waiting} {text}".strip()
                waiting = ""
            waiting = f"{waiting} {mark}".strip()
            start = stop


def _conformer_ta_stream(audio, model, parts, verbatim, spoken=()):
    """Small Tamil IndicConformer version of transcribe_stream. It gives the time
    of each word, so pauses go where they were and long ones start a new line."""
    def heard_in(start, end):
        words = model.words(audio[start:end])
        if verbatim:
            words = _mark_long_sounds(audio[start:end], 0, (end - start) / 16000, words, True)
        return [(start / 16000 + at, marks.later(word, start / 16000)) for at, word in words]

    def lines():
        """(start, end, speaker, words) in seconds, with the pauses among the words."""
        chunks = [(start, end, heard_in(start, end))
                  for start, end in indic_conformer.speech_chunks(audio, VAD_THRESHOLD)]
        heard = [w for _, _, words in chunks for w in words]
        left = find_pauses(audio, parts, heard) if verbatim else []
        for start, end, words in chunks:
            start, end = start / 16000, end / 16000
            line, who = [], speakers.at(words[0][0], spoken) if words else None
            for at, word in words:
                now, before = speakers.at(at, spoken), []
                while left and sum(left[0]) / 2 <= at:
                    before.append(left.pop(0))
                stop, go = (before[0][0], before[-1][1]) if before else (at, at)
                long = any(b - a >= NEW_LINE_PAUSE_S for a, b in before)
                if line and (long or now != who):
                    yield start, max(start, stop), who, line
                    line = []
                if not line and (before or now != who):
                    start = max(start, go)
                line += [*((b, marks.pause(b - a)) for a, b in before), (at, word)]
                who = now
            if line:
                yield start, end, who, line

    def pieces():
        for start, end, who, words in _short_lines(lines()):
            yield (int(start * 16000), int(end * 16000),
                   speakers.label(who) + " ".join(w for _, w in words),
                   _doubtful(words, DOUBT["indic-conformer-ta"]))

    yield from _piece_events("indic-conformer-ta", "ta", 1.0, audio, pieces(), spoken)


def _whisper_tamil_stream(audio, model, hotwords: str | None, pauses=(), spoken=()):
    """Tamil Whisper version of transcribe_stream: same events, Tamil only.

    This fine-tune drops speech when it is given Whisper's usual 30 s windows
    (80 words on a 68 s test recording, against 115 in pieces of up to 10 s),
    so the audio is cut at pauses into short pieces first.
    """
    hot = hotwords.strip() if hotwords and hotwords.strip() else None

    def transcribe(clip):
        segs, _ = model.transcribe(
            clip, language="ta", beam_size=BEAM_SIZE,
            condition_on_previous_text=False, without_timestamps=True,
            temperature=[0.0, 0.2, 0.4], compression_ratio_threshold=2.4,
            log_prob_threshold=None, no_speech_threshold=None,
            vad_filter=False, hotwords=hot)
        return " ".join(x.text.strip() for x in segs).strip()

    chunks = indic_conformer.speech_chunks(audio, VAD_THRESHOLD, WHISPER_TAMIL_PIECE_S)
    pieces = (_marked_pieces(audio, chunks, pauses, transcribe, spoken) if pauses or spoken else
              ((a, b, transcribe(audio[a:b])) for a, b in chunks))
    yield from _piece_events("whisper-tamil", "ta", 1.0, audio, pieces, spoken)


def _conformer_stream(audio, model, pauses=(), spoken=()):
    """IndicConformer version of transcribe_stream: same events, Tamil only."""
    chunks = indic_conformer.speech_chunks(audio, VAD_THRESHOLD)
    pieces = (_marked_pieces(audio, chunks, pauses, model.transcribe, spoken) if pauses or spoken else
              ((a, b, model.transcribe(audio[a:b])) for a, b in chunks))
    yield from _piece_events("indic-conformer", "ta", 1.0, audio, pieces, spoken)


def _indic_transcribe_stream(audio, model, language: str | None, pauses=(), spoken=()):
    """Indic-Transcribe version of transcribe_stream: same events."""
    prob = 1.0
    if language == "mix":
        language = "ta"  # it writes one script; mixed speech is heard as Tamil
    elif language not in indic_transcribe_local.LANGS:
        language, prob = model.identify(audio)
    pieces = (_marked_pieces(
        audio, indic_conformer.speech_chunks(audio, VAD_THRESHOLD, indic_transcribe_local.MAX_PIECE_S),
        pauses, lambda clip: model.transcribe(clip, language), spoken) if pauses or spoken else
        model.pieces(audio, language, VAD_THRESHOLD))
    yield from _piece_events("indic-transcribe", language, prob, audio, pieces, spoken)


def _piece_events(name, language, prob, audio, pieces, spoken=(), rate=16000):
    """Turn (start sample, end sample, text) pieces into the stream's events. A fourth
    part, where there is one, lists the words the model was unsure of."""
    yield {
        "type": "meta",
        "language": language,
        "language_probability": round(prob, 3),
        "duration": round(len(audio) / rate, 2),
        "model": name,
    }
    parts, rom_parts = [], []
    for start, end, text, *doubt in pieces:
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
            "doubt": doubt[0] if doubt else [],
        }
    between = "\n" if spoken else " "  # a speaker's label starts a line
    yield {"type": "done", "text": between.join(parts), "tanglish": between.join(rom_parts)}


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
