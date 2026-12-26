"""
Batch-transcribe local video/audio files with Whisper large-v3 into Word (.docx).

Reuses the same faster-whisper pipeline as the web app (transcription.py), so
results match what the UI produces. The audio track is pulled out of .mp4 /
.mov / .mkv etc. by PyAV, so no separate ffmpeg install is needed.

CONFIDENTIALITY: transcript text is written ONLY to the .docx file. Nothing
spoken in the recording is printed to the console or logged anywhere; the
console shows progress (file, duration, % done) only.

Usage (from the repo root, with the project venv):

    .venv\\Scripts\\python backend\\transcribe_videos.py "C:\\path\\video1.mp4" "C:\\path\\video2.mp4"
    .venv\\Scripts\\python backend\\transcribe_videos.py "C:\\path\\folder_of_videos"
    .venv\\Scripts\\python backend\\transcribe_videos.py clip.mp4 --language ta --out transcripts

For each input it writes <name>.docx next to the video (or into --out).
"""

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

MEDIA_EXTENSIONS = {
    ".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v", ".3gp", ".wmv",
    ".mpeg", ".mpg", ".flv", ".ts",
    ".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".opus", ".wma", ".amr",
}


def parse_args():
    p = argparse.ArgumentParser(description="Transcribe video/audio files with Whisper large-v3 into Word documents.")
    p.add_argument("paths", nargs="+", help="Video/audio files, or folders containing them.")
    p.add_argument("--language", default="auto", choices=["auto", "en", "ta", "mix"],
                   help="Spoken language: auto-detect (default), en, ta, or mix (Tamil+English code-switched).")
    p.add_argument("--style", default="colloquial", choices=["colloquial", "formal"],
                   help="Tamil spelling style: colloquial = spoken Tamil as actually said "
                        "(போறேன், அவங்க, இருக்கு) [default]; formal = written Tamil.")
    p.add_argument("--model", default="large", choices=["small", "medium", "large"],
                   help="Whisper model size (default: large = large-v3).")
    p.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"],
                   help="auto = try the GPU, fall back to CPU if CUDA fails.")
    p.add_argument("--out", help="Output folder for the .docx files (default: next to each input file).")
    p.add_argument("--hotwords", help="Names/terms to bias spelling toward, e.g. \"Chennai, Coimbatore\".")
    p.add_argument("--timestamps", action="store_true",
                   help="Prefix each paragraph with its [hh:mm:ss] start time (off by default).")
    return p.parse_args()


def collect_inputs(paths):
    files = []
    for raw in paths:
        p = Path(raw).expanduser()
        if p.is_dir():
            files.extend(sorted(f for f in p.iterdir() if f.suffix.lower() in MEDIA_EXTENSIONS))
        elif p.is_file():
            files.append(p)
        else:
            print(f"[skip] not found: {p}", file=sys.stderr)
    return files


def fmt_ts(seconds):
    s = int(seconds)
    return f"{s // 3600:02}:{s % 3600 // 60:02}:{s % 60:02}"


def write_docx(target, source, meta, segments, tanglish, timestamps=False):
    from docx import Document
    from docx.shared import Pt, RGBColor

    doc = Document()
    doc.add_heading(source.stem, level=1)

    info = doc.add_paragraph()
    lines = [
        f"Source file: {source.name}",
        f"Duration: {fmt_ts(meta.get('duration') or 0)}",
        f"Language: {meta.get('language')} (confidence {meta.get('language_probability')})",
        f"Model: Whisper {meta.get('model_id')}",
        f"Tamil style: {meta.get('style')}",
        f"Transcribed: {datetime.now():%Y-%m-%d %H:%M}",
    ]
    for i, line in enumerate(lines):
        run = info.add_run(line)
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor(0x59, 0x59, 0x59)
        if i < len(lines) - 1:
            run.add_break()

    doc.add_heading("Transcript", level=2)
    if not segments:
        doc.add_paragraph("(No speech detected.)")
    for seg in segments:
        para = doc.add_paragraph()
        if timestamps:
            ts = para.add_run(f"[{fmt_ts(seg['start'])}]  ")
            ts.bold = True
            ts.font.color.rgb = RGBColor(0x59, 0x59, 0x59)
        para.add_run(seg["text"])

    if tanglish:
        doc.add_heading("Tanglish (romanized)", level=2)
        for seg in segments:
            if seg.get("tanglish"):
                para = doc.add_paragraph()
                if timestamps:
                    ts = para.add_run(f"[{fmt_ts(seg['start'])}]  ")
                    ts.bold = True
                    ts.font.color.rgb = RGBColor(0x59, 0x59, 0x59)
                para.add_run(seg["tanglish"])

    doc.save(target)


def setup_device(transcription, device, model_size):
    """Pick cuda/cpu and prove the model actually runs there before batch work."""
    import numpy as np

    candidates = {"cuda": [("cuda", "float16")],
                  "cpu": [("cpu", "int8")],
                  "auto": [("cuda", "float16"), ("cpu", "int8")]}[device]
    last_err = None
    for dev, compute in candidates:
        transcription.DEVICE = dev
        transcription.COMPUTE_TYPE = compute
        transcription._models.clear()
        try:
            print(f"Loading Whisper {transcription.MODEL_ALIASES[model_size]} on {dev} ({compute})...", flush=True)
            model = transcription.get_model(model_size)
            # Run the encoder once so missing CUDA/cuDNN DLLs surface now, not mid-batch.
            model.detect_language(np.zeros(16000, dtype=np.float32))
            return dev
        except Exception as e:  # noqa: BLE001 - any backend failure -> try next device
            last_err = e
            print(f"  {dev} unavailable: {type(e).__name__}: {e}", file=sys.stderr)
    raise SystemExit(f"Could not load the model on any device: {last_err}")


def main():
    args = parse_args()
    files = collect_inputs(args.paths)
    if not files:
        raise SystemExit("No media files to transcribe.")

    # transcription.py lives alongside this script.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import transcription

    setup_device(transcription, args.device, args.model)
    language = None if args.language == "auto" else args.language

    out_dir = Path(args.out).expanduser() if args.out else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)

    failures = []
    for idx, path in enumerate(files, 1):
        print(f"\n[{idx}/{len(files)}] {path.name}", flush=True)
        t0 = time.time()
        meta, segments, tanglish = {}, [], ""
        try:
            for evt in transcription.transcribe_stream(
                str(path), language=language, model=args.model, hotwords=args.hotwords,
                style=args.style,
            ):
                if evt["type"] == "meta":
                    meta = evt
                    meta["model_id"] = transcription.MODEL_ALIASES[evt["model"]]
                    meta["style"] = args.style
                    print(f"  language={evt['language']}  duration={fmt_ts(evt['duration'])}", flush=True)
                elif evt["type"] == "segment":
                    segments.append({k: evt[k] for k in ("start", "end", "text", "tanglish")})
                    # Progress only - never the transcript text itself.
                    dur = meta.get("duration") or 0
                    pct = min(100, int(100 * evt["end"] / dur)) if dur else 0
                    print(f"\r  progress: {pct:3d}%  ({len(segments)} segments)", end="", flush=True)
                elif evt["type"] == "done":
                    tanglish = evt.get("tanglish", "")
            print()
            target = (out_dir or path.parent) / f"{path.stem}.docx"
            write_docx(target, path, meta, segments, tanglish, timestamps=args.timestamps)
        except Exception as e:  # noqa: BLE001 - keep going with the remaining files
            # Only the exception type is shown, so no transcript text can leak via an error message.
            print(f"\n  FAILED: {type(e).__name__}", file=sys.stderr)
            failures.append(path)
            continue

        print(f"  done in {time.time() - t0:.0f}s -> {target}", flush=True)

    print(f"\nFinished: {len(files) - len(failures)}/{len(files)} transcribed.")
    if failures:
        print("Failed:\n  " + "\n  ".join(str(f) for f in failures), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    main()
