"""
Speech Elf — reading an uploaded recording safely.

FFmpeg decides what a file is from its contents, not its name, and some formats
are playlists that point to other files or web addresses. So only real audio and
video containers are opened, only common audio codecs are decoded, and only the
file itself may be read. A length limit stops a small file that unpacks into
days of audio from using up the memory.
"""

import gc
import itertools
import os
from fractions import Fraction

import av
import numpy as np

SAMPLE_RATE = 16000
MAX_AUDIO_HOURS = float(os.environ.get("MAX_AUDIO_HOURS", "4"))

FORMATS = ("mp3,wav,w64,mov,mp4,m4a,3gp,ogg,flac,aac,asf,amr,amrnb,amrwb,"
           "matroska,webm,avi,mpeg,mpegts,flv")
CODECS = ("mp1", "mp2", "mp3", "aac", "ac3", "eac3", "opus", "vorbis", "flac", "alac",
          "wmav", "wmapro", "wmalossless", "amr", "pcm_", "adpcm_", "gsm", "libopencore_amr",
          "libopus", "libvorbis", "speex", "libspeex", "nellymoser")


# The kinds of edited audio on offer: FFmpeg's encoder and the type to send it as.
SAVE_AS = {"mp3": ("libmp3lame", "audio/mpeg"), "wav": ("pcm_s16le", "audio/wav")}
SAVE_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)


def load_audio(path: str, parts: list | None = None) -> np.ndarray:
    """The recording as mono 16 kHz float32, as faster-whisper's own reader gives it.

    parts, [(start, end)] in seconds and in order, keeps only those and joins them.
    An end of None is the end of the recording. Reading stops after the last part."""
    pieces = [piece for piece, _, _ in _kept(path, parts, SAMPLE_RATE, "mono")]
    return np.concatenate(pieces).astype(np.float32) / 32768.0


def save_audio(path: str, parts: list | None, out: str, kind: str) -> None:
    """The same parts joined in a new file, with the sound quality of the recording.
    A video's picture and any details stored in the recording are left out."""
    with av.open(out, mode="w", format=kind) as container:
        stream, done = None, 0
        for piece, rate, layout in _kept(path, parts):
            if stream is None:
                stream = container.add_stream(SAVE_AS[kind][0], rate=rate, layout=layout)
                if kind == "mp3":  # the most that low rates allow is less
                    stream.bit_rate = 64000 if rate < 16000 else 128000 if rate < 32000 else 192000
            frame = av.AudioFrame.from_ndarray(piece.reshape(1, -1), format="s16", layout=layout)
            frame.sample_rate, frame.pts, frame.time_base = rate, done, Fraction(1, rate)
            done += frame.samples
            container.mux(stream.encode(frame))
        container.mux(stream.encode(None))


def _kept(path: str, parts: list | None, rate: int | None = None, layout: str | None = None):
    """Yields (samples, rate, layout) for the sound in these parts, a little at a time.
    The recording's own rate and channels (at most 48 kHz stereo) unless given."""
    wanted = parts or [(0, None)]
    resampler, total, any_kept = None, 0, False
    try:
        with av.open(path, mode="r", metadata_errors="ignore", options={
                "format_whitelist": FORMATS, "protocol_whitelist": "file"}) as container:
            if not container.streams.audio:
                raise ValueError("This file has no sound in it.")
            stream = container.streams.audio[0]
            if not stream.codec_context.name.startswith(CODECS):
                raise ValueError("This kind of audio is not supported. Convert it to MP3 or WAV.")
            for frame in itertools.chain(_frames(container, stream), [None]):
                if resampler is None:
                    if frame is None:
                        break
                    rate = rate or next((r for r in SAVE_RATES if r >= frame.sample_rate), 48000)
                    layout = layout or ("mono" if frame.layout.nb_channels == 1 else "stereo")
                    channels = 1 if layout == "mono" else 2
                    resampler = av.AudioResampler(format="s16", layout=layout, rate=rate)
                    spans = [(round(start * rate), None if end is None else round(end * rate))
                             for start, end in wanted]
                if frame is not None:
                    frame.pts = None  # ignore broken timestamps
                for out in resampler.resample(frame):
                    piece = out.to_ndarray().reshape(-1)
                    length = len(piece) // channels
                    if total + length > MAX_AUDIO_HOURS * 3600 * rate:
                        raise ValueError(f"Recordings can be at most {MAX_AUDIO_HOURS:g} hours long.")
                    for a, b in spans:
                        kept = piece[max(0, a - total) * channels:
                                     None if b is None else max(0, b - total) * channels]
                        if len(kept):
                            any_kept = True
                            yield kept, rate, layout
                    total += length
                if spans[-1][1] is not None and total >= spans[-1][1]:
                    break
    except av.error.FFmpegError as e:
        raise ValueError("This file could not be read as a recording.") from e
    finally:
        del resampler
        gc.collect()  # FFmpeg's resampler is otherwise freed late
    if not any_kept:
        raise ValueError("The part you chose starts after the end of the recording." if total
                         else "This file has no sound in it.")


def time_in_recording(seconds: float, parts: list | None, is_end: bool = False) -> float:
    """Where a moment of the joined parts is in the whole recording. A moment where
    two parts meet is the end of one or the start of the next."""
    for start, end in parts or [(0, None)]:
        if end is None or seconds < end - start or (is_end and seconds <= end - start):
            return start + seconds
        seconds -= end - start
    return end


def _frames(container, stream):
    frames = container.decode(stream)
    while True:
        try:
            yield next(frames)
        except StopIteration:
            return
        except av.error.InvalidDataError:
            continue  # skip a damaged stretch
