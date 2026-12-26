"""
Who speaks when, for recordings with up to three people. Runs on this machine
from backend/models/speakers:

    segmentation.onnx   pyannote segmentation 3.0 (MIT licence)
    voices.onnx         WeSpeaker ResNet34-LM, VoxCeleb (CC BY 4.0)

Voices are compared only within one recording. Nothing about a voice is kept, so
no one is recognised from one recording to the next.
"""

from pathlib import Path

import numpy as np

MODEL_DIR = Path(__file__).resolve().parent / "models" / "speakers"
SEGMENTATION, VOICES = MODEL_DIR / "segmentation.onnx", MODEL_DIR / "voices.onnx"
MOST = 3
# How different two voices must be to count as two people, when the number isn't given.
APART = 0.8


def is_downloaded() -> bool:
    return SEGMENTATION.is_file() and VOICES.is_file()


def turns(audio: np.ndarray, count: int = 0) -> list[tuple[float, float, int]]:
    """(start, end, speaker) in seconds and in order. Speakers are numbered from 1
    as they first speak. A count of 0 works out how many there are, up to MOST."""
    found = _find(audio, count)
    if not count and len({who for *_, who in found}) > MOST:
        found = _find(audio, MOST)
    numbers: dict[int, int] = {}
    return [(start, end, numbers.setdefault(who, len(numbers) + 1))
            for start, end, who in found]


def _find(audio, count):
    if not is_downloaded():
        raise RuntimeError("The speaker models are not downloaded.")
    import sherpa_onnx as so

    config = so.OfflineSpeakerDiarizationConfig(
        segmentation=so.OfflineSpeakerSegmentationModelConfig(
            pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(SEGMENTATION)),
            num_threads=4),
        embedding=so.SpeakerEmbeddingExtractorConfig(model=str(VOICES), num_threads=4),
        clustering=so.FastClusteringConfig(num_clusters=count or -1, threshold=APART),
        min_duration_on=0.3, min_duration_off=0.5)
    result = so.OfflineSpeakerDiarization(config).process(audio).sort_by_start_time()
    return [(s.start, s.end, s.speaker) for s in result]


def at(when: float, spoken: list) -> int | None:
    """The speaker at this moment, or the nearest one."""
    if not spoken:
        return None
    return min(spoken, key=lambda t: max(t[0] - when, when - t[1], 0))[2]


def changes(spoken: list) -> list[float]:
    """The moments when the speaker changes."""
    return sorted((a[1] + b[0]) / 2 for a, b in zip(spoken, spoken[1:]) if a[2] != b[2])


def label(who: int | None) -> str:
    return f"S{who}: " if who else ""
