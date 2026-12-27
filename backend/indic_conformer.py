"""
IndicConformer 600M (AI4Bharat, MIT licence), Tamil, run locally with ONNX.

This is a small runner written for Speech Elf. It reads the model's weight
files from backend/models/ and never runs the Python code that ships with the
model, so nothing here can reach the network.

The model takes one stretch of speech at a time, so recordings are split at
pauses into pieces of at most MAX_CHUNK_S seconds. It has no way to accept key
terms or a prompt, unlike Whisper.
"""

import json
import os
from pathlib import Path

import numpy as np

MODEL_DIR = Path(__file__).resolve().parent / "models" / "indic-conformer-600m"
ASSETS = MODEL_DIR / "assets"
LANG = "ta"
SAMPLE_RATE = 16000
MAX_CHUNK_S = 20.0
BLANK = 256          # also the start-of-sequence token
MAX_SYMBOLS = 10     # per encoder frame
RNN_LAYERS, RNN_HIDDEN = 2, 640

COMPONENTS = ("encoder", "rnnt_decoder", "joint_enc", "joint_pred",
              "joint_pre_net", f"joint_post_net_{LANG}")


def is_downloaded() -> bool:
    return all((ASSETS / f"{n}.onnx").is_file() for n in COMPONENTS) and all(
        (ASSETS / f).is_file() for f in ("preprocessor.ts", "vocab.json"))


class IndicConformer:
    def __init__(self):
        if not is_downloaded():
            raise RuntimeError("IndicConformer is not downloaded.")
        import onnxruntime as ort
        import torch

        self._torch = torch
        self._pre = torch.jit.load(str(ASSETS / "preprocessor.ts"), map_location="cpu")
        opts = ort.SessionOptions()
        threads = int(os.environ.get("INDIC_THREADS", "0"))
        if threads:
            opts.intra_op_num_threads = threads
        self._s = {n: ort.InferenceSession(str(ASSETS / f"{n}.onnx"), opts,
                                           providers=["CPUExecutionProvider"])
                   for n in COMPONENTS}
        self._vocab = json.loads((ASSETS / "vocab.json").read_text(encoding="utf-8"))[LANG]

    def transcribe(self, wav: np.ndarray) -> str:
        """Greedy RNNT decoding of one mono 16 kHz float32 clip."""
        torch, s = self._torch, self._s
        with torch.no_grad():
            feats, length = self._pre(
                input_signal=torch.from_numpy(wav).unsqueeze(0),
                length=torch.tensor([len(wav)]))
        enc, enc_len = s["encoder"].run(
            ["outputs", "encoded_lengths"],
            {"audio_signal": feats.numpy(), "length": length.numpy()})
        joint_enc = s["joint_enc"].run(["output"], {"input": enc.transpose(0, 2, 1)})[0]

        state = tuple(np.zeros((RNN_LAYERS, 1, RNN_HIDDEN), dtype=np.float32)
                      for _ in range(2))
        last, tokens, pred = BLANK, [], None
        for t in range(int(enc_len[0])):
            for _ in range(MAX_SYMBOLS):
                if pred is None:  # only changes when a token is emitted
                    g, _, s0, s1 = s["rnnt_decoder"].run(
                        ["outputs", "prednet_lengths", "states", "162"],
                        {"targets": np.array([[last]], dtype=np.int32),
                         "target_length": np.array([1], dtype=np.int32),
                         "states.1": state[0], "onnx::Slice_3": state[1]})
                    pred = s["joint_pred"].run(["output"], {"input": g.transpose(0, 2, 1)})[0]
                x = s["joint_pre_net"].run(
                    ["output"], {"input": joint_enc[:, t:t + 1, :] + pred})[0]
                logits = s[f"joint_post_net_{LANG}"].run(["output"], {"input": x})[0]
                token = int(logits.argmax())
                if token == BLANK:
                    break
                tokens.append(token)
                last, state, pred = token, (s0, s1), None
        return "".join(self._vocab[i] for i in tokens).replace("▁", " ").strip()


def speech_chunks(audio: np.ndarray, threshold: float,
                  max_s: float = MAX_CHUNK_S) -> list[tuple[int, int]]:
    """Speech regions as sample ranges, joined up to max_s seconds each."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    limit = int(max_s * SAMPLE_RATE)
    regions = get_speech_timestamps(audio, VadOptions(
        threshold=threshold, min_silence_duration_ms=300, speech_pad_ms=200))
    out: list[tuple[int, int]] = []
    for r in regions:
        start, end = r["start"], r["end"]
        if out and end - out[-1][0] <= limit:
            out[-1] = (out[-1][0], end)
            continue
        while end - start > limit:  # nobody paused: cut where it is quietest, not mid-word
            cut = _quietest(audio, start + limit // 2, start + limit)
            out.append((start, cut))
            start = cut
        out.append((start, end))
    return out


def _quietest(audio: np.ndarray, start: int, end: int) -> int:
    """The middle of the quietest 60 ms between two places."""
    step, width = SAMPLE_RATE // 100, 6
    power = (audio[start:end][:(end - start) // step * step].reshape(-1, step) ** 2).mean(1)
    sums = np.cumsum(np.pad(power, (1, 0)))
    return start + (int(np.argmin(sums[width:] - sums[:-width])) + width // 2) * step
