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

import av
import numpy as np

SAMPLE_RATE = 16000
MAX_AUDIO_HOURS = float(os.environ.get("MAX_AUDIO_HOURS", "4"))

FORMATS = ("mp3,wav,w64,mov,mp4,m4a,3gp,ogg,flac,aac,asf,amr,amrnb,amrwb,"
           "matroska,webm,avi,mpeg,mpegts,flv")
CODECS = ("mp1", "mp2", "mp3", "aac", "ac3", "eac3", "opus", "vorbis", "flac", "alac",
          "wmav", "wmapro", "wmalossless", "amr", "pcm_", "adpcm_", "gsm", "libopencore_amr",
          "libopus", "libvorbis", "speex", "libspeex", "nellymoser")


def load_audio(path: str, parts: list | None = None) -> np.ndarray:
    """The recording as mono 16 kHz float32, as faster-whisper's own reader gives it.

    parts, [(start, end)] in seconds and in order, keeps only those and joins them.
    An end of None is the end of the recording. Reading stops after the last part."""
    wanted = [(round(start * SAMPLE_RATE), None if end is None else round(end * SAMPLE_RATE))
              for start, end in parts or [(0, None)]]
    last = wanted[-1][1]
    resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    limit = int(MAX_AUDIO_HOURS * 3600 * SAMPLE_RATE)
    pieces, total = [], 0
    try:
        with av.open(path, mode="r", metadata_errors="ignore", options={
                "format_whitelist": FORMATS, "protocol_whitelist": "file"}) as container:
            if not container.streams.audio:
                raise ValueError("This file has no sound in it.")
            stream = container.streams.audio[0]
            if not stream.codec_context.name.startswith(CODECS):
                raise ValueError("This kind of audio is not supported. Convert it to MP3 or WAV.")
            for frame in itertools.chain(_frames(container, stream), [None]):
                if frame is not None:
                    frame.pts = None  # ignore broken timestamps
                for out in resampler.resample(frame):
                    piece = out.to_ndarray().reshape(-1)
                    kept = [piece[max(0, a - total):None if b is None else max(0, b - total)]
                            for a, b in wanted]
                    total += len(piece)
                    if total > limit:
                        raise ValueError(f"Recordings can be at most {MAX_AUDIO_HOURS:g} hours long.")
                    pieces += [k for k in kept if len(k)]
                if last is not None and total >= last:
                    break
    except av.error.FFmpegError as e:
        raise ValueError("This file could not be read as a recording.") from e
    finally:
        del resampler
        gc.collect()  # FFmpeg's resampler is otherwise freed late
    if total and not pieces:
        raise ValueError("The part you chose starts after the end of the recording.")
    if not pieces:
        raise ValueError("This file has no sound in it.")
    return np.concatenate(pieces).astype(np.float32) / 32768.0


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
