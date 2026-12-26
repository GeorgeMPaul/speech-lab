"""
Compare the app's speech models on the same recordings, on this machine only.

Each model runs in its own process through transcription.transcribe_stream, the
same code the Transcribe tab uses, so results match the app. Network
connections are blocked while a model runs.

    cd backend
    ..\\.venv\\Scripts\\python compare_models.py run "C:\\path\\a.mp4" "C:\\path\\b.mp4"
    ..\\.venv\\Scripts\\python compare_models.py report

To get error rates, put a hand-checked transcript of each recording in
comparison/reference/<recording name>.txt (UTF-8, what was actually said, no
speaker labels), then run `report` again. The models are not re-run.

CONFIDENTIALITY: transcripts are written only to the comparison/ folder, which
git ignores. The console shows timings and scores, never transcript text.
"""

import argparse
import html
import json
import os
import re
import statistics
import subprocess
import sys
import time
import unicodedata
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "comparison"
RUNS = OUT / "runs"
REFS = OUT / "reference"
LABELS = {
    "small": "Whisper small",
    "medium": "Whisper medium",
    "large": "Whisper large-v3",
    "whisper-verbatim": "Verbatim Whisper, English",
    "whisper-tamil": "Tamil Whisper large-v2",
    "indic-conformer-ta": "IndicConformer Tamil",
    "indic-conformer": "IndicConformer 600M",
    "indic-transcribe": "Indic-Transcribe core",
}


# ---------- scoring ----------

def normalise(text):
    """Drop punctuation but keep Tamil vowel signs and the pulli."""
    kept = []
    for ch in unicodedata.normalize("NFC", text).lower():
        cat = unicodedata.category(ch)
        if cat[0] in "LMN":
            kept.append(ch)
        elif cat != "Cf":
            kept.append(" ")
    return " ".join("".join(kept).split())


def for_scoring(text):
    """normalise(), with English words respelled in Tamil letters.

    Some models write "dog" and others "டாக்". Neither is a mistake, so
    comparison/loanwords.json maps one to the other before scoring.
    """
    path = OUT / "loanwords.json"
    table = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return " ".join(table.get(w, w) for w in normalise(text).split())


def letters(text):
    """Tamil letters: a base character together with its attached signs."""
    out = []
    for ch in text.replace(" ", ""):
        if out and unicodedata.category(ch)[0] == "M":
            out[-1] += ch
        else:
            out.append(ch)
    return out


def edits(ref, hyp):
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i]
        for j, h in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + (r != h)))
        prev = cur
    return prev[-1]


def agreement(a, b):
    """Letter-level similarity of two outputs, 0 to 1. Not accuracy."""
    a, b = letters(normalise(a)), letters(normalise(b))
    return 1 - edits(a, b) / max(len(a), len(b), 1)


def repeated_share(text, n=4):
    """Share of 4-word sequences already seen: high means the model looped."""
    w = normalise(text).split()
    grams = [tuple(w[i:i + n]) for i in range(len(w) - n + 1)]
    return 1 - len(set(grams)) / len(grams) if grams else 0.0


# ---------- one model, one process ----------

def block_network():
    import socket

    def refuse(*_a, **_k):
        raise OSError("network is blocked during the comparison")
    socket.socket.connect = refuse
    socket.socket.connect_ex = refuse
    socket.create_connection = refuse
    socket.getaddrinfo = refuse


def peak_memory_mb():
    if os.name != "nt":
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (n, ctypes.c_size_t) for n in
            ("peak_ws", "ws", "a", "b", "c", "d", "pagefile", "peak_pagefile")]
    c = Counters()
    c.cb = ctypes.sizeof(c)
    k32 = ctypes.WinDLL("kernel32")
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.K32GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    if not k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
        return None
    return c.peak_ws / 1024 / 1024


def worker(args):
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    import transcription
    block_network()

    t0 = time.perf_counter()
    transcription.get_model(args.model)
    load_s = time.perf_counter() - t0

    results = []
    for path in map(Path, args.paths):
        times, texts, segments, meta = [], [], [], {}
        for _ in range(args.repeats):
            segments = []
            t0 = time.perf_counter()
            for evt in transcription.transcribe_stream(
                    str(path), language=args.language, model=args.model):
                if evt["type"] == "meta":
                    meta = evt
                elif evt["type"] == "segment":
                    segments.append({k: evt[k] for k in ("start", "end", "text")})
                elif evt["type"] == "done":
                    texts.append(evt["text"])
            times.append(time.perf_counter() - t0)
        results.append({"file": path.stem, "duration": meta["duration"],
                        "times": times, "identical_runs": len(set(texts)) == 1,
                        "text": texts[0], "segments": segments})
        print(f"  {LABELS[args.model]}: {path.name} "
              f"{statistics.median(times):.1f}s for {meta['duration']:.0f}s of audio",
              flush=True)
    RUNS.mkdir(parents=True, exist_ok=True)
    (RUNS / f"{args.model}.json").write_text(json.dumps({
        "model": args.model, "device": transcription.DEVICE,
        "compute": transcription.COMPUTE_TYPE, "beam": transcription.BEAM_SIZE,
        "language": args.language, "load_s": load_s,
        "peak_memory_mb": peak_memory_mb(), "results": results,
    }, ensure_ascii=False, indent=1), encoding="utf-8")


def run(args):
    import transcription
    ready = [m["id"] for m in transcription.model_status() if m["available"]]
    failed = []
    for m in args.models or ready:
        if m not in ready:
            print(f"  {LABELS[m]}: skipped, not on this machine")
            continue
        code = subprocess.call([sys.executable, __file__, "worker", m, *args.paths,
                                "--language", args.language,
                                "--repeats", str(args.repeats)])
        if code:
            failed.append(m)
    report(args)
    if failed:
        sys.exit("Failed: " + ", ".join(failed))


# ---------- report ----------

def report(_args):
    runs = [json.loads((RUNS / f"{m}.json").read_text(encoding="utf-8"))
            for m in LABELS if (RUNS / f"{m}.json").is_file()]
    if not runs:
        sys.exit("Nothing to report yet. Use `run` first.")
    files = list(dict.fromkeys(r["file"] for run_ in runs for r in run_["results"]))
    by = {(x["model"], r["file"]): r for x in runs for r in x["results"]}
    refs = {f: (REFS / f"{f}.txt").read_text(encoding="utf-8-sig")
            for f in files if (REFS / f"{f}.txt").is_file()}
    e = html.escape
    summary, body = [], []

    rows = []
    for x in runs:
        rs = x["results"]
        audio = sum(r["duration"] for r in rs)
        speed = sum(statistics.median(r["times"]) for r in rs) / audio
        s = {"model": x["model"], "seconds_per_audio_second": round(speed, 2),
             "load_s": round(x["load_s"], 1), "peak_memory_mb": x["peak_memory_mb"],
             "identical_runs": all(r["identical_runs"] for r in rs),
             "words": {r["file"]: len(normalise(r["text"]).split()) for r in rs},
             "repeated": {r["file"]: round(repeated_share(r["text"]), 3) for r in rs},
             "english_letters": {
                 r["file"]: round(len(re.findall("[A-Za-z]", r["text"]))
                                  / max(len(letters(r["text"])), 1), 3) for r in rs}}
        scored = [(r, refs[r["file"]]) for r in rs if r["file"] in refs]
        wer = cer = None
        if scored:
            pairs = [(for_scoring(ref), for_scoring(r["text"])) for r, ref in scored]
            wer = (sum(edits(a.split(), b.split()) for a, b in pairs)
                   / sum(len(a.split()) for a, _ in pairs))
            cer = (sum(edits(letters(a), letters(b)) for a, b in pairs)
                   / sum(len(letters(a)) for a, _ in pairs))
            s["wer"], s["cer"] = round(wer, 4), round(cer, 4)
        summary.append(s)
        rows.append("<tr><th>" + e(LABELS[x["model"]]) + "</th>" + "".join(
            f"<td>{v}</td>" for v in (
                f"{wer:.1%}" if wer is not None else "–",
                f"{cer:.1%}" if cer is not None else "–",
                f"{speed * 60:.0f} s", f"{x['load_s']:.1f} s",
                f"{x['peak_memory_mb'] / 1024:.1f} GB" if x["peak_memory_mb"] else "–",
                " / ".join(str(v) for v in s["words"].values()),
                " / ".join(f"{v:.0%}" for v in s["repeated"].values()),
            )) + "</tr>")
    x0 = runs[0]
    body.append(f"""<h2>Summary</h2><div class="scroll"><table><tr><th>Model</th>
<th>Word error rate</th><th>Letter error rate</th><th>Time per minute of audio</th>
<th>Load time</th><th>Peak memory</th><th>Words written</th><th>Repeated phrases</th></tr>
{''.join(rows)}</table></div>
<p class="note">Whisper settings: {e(x0['device'])}, {e(x0['compute'])}, beam {x0['beam']},
language {e(x0['language'])}. Paired figures are in recording order: {e(', '.join(files))}.
Repeated phrases is the share of four-word sequences that already appeared; a high
figure usually means the model got stuck in a loop.</p>""")
    if (OUT / "notes.txt").is_file():
        body.append("".join(f"<p class='warn'>{e(n)}</p>" for n in
                            (OUT / "notes.txt").read_text(encoding="utf-8").splitlines() if n))
    if len(refs) < len(files):
        missing = ", ".join(f"{f}.txt" for f in files if f not in refs)
        body.append(f"""<p class="warn"><strong>Accuracy is not measured for every recording.</strong>
It needs a hand-checked transcript of what was said. Save it in
<code>{e(str(REFS))}</code> as {e(missing)}, then run
<code>compare_models.py report</code>.</p>""")

    spots_file, spot_scores = OUT / "spots.json", {}
    if spots_file.is_file():
        spots = json.loads(spots_file.read_text(encoding="utf-8"))
        ms = [x["model"] for x in runs]
        hit = {(m, i): bool(re.search(sp["pattern"], by[m, sp["file"]]["text"]))
               for m in ms for i, sp in enumerate(spots) if (m, sp["file"]) in by}
        spot_scores = {m: sum(hit.get((m, i), False) for i in range(len(spots))) for m in ms}
        body.append("<h2>Places you corrected</h2><p class='note'>Whether each model wrote what "
                    "you marked as actually said. A final -m or -n counts as the same. These "
                    "places were found by correcting Whisper large-v3's transcript, so this check "
                    "is stacked against Whisper large-v3.</p><div class='scroll'><table><tr><th>Said</th>"
                    + "".join(f"<th>{e(LABELS[m])}</th>" for m in ms) + "</tr>"
                    + "".join(f"<tr><th>{e(sp['said'])}</th>" + "".join(
                        f"<td>{'Yes' if hit.get((m, i)) else 'No'}</td>" for m in ms) + "</tr>"
                        for i, sp in enumerate(spots))
                    + "<tr><th>Total</th>" + "".join(
                        f"<td>{spot_scores[m]} of {len(spots)}</td>" for m in ms)
                    + "</tr></table></div>")

    agree = {}
    for f in files:
        ms = [x["model"] for x in runs if (x["model"], f) in by]
        agree[f] = {f"{a}|{b}": round(agreement(by[a, f]["text"], by[b, f]["text"]), 3)
                    for a, b in combinations(ms, 2)}
        cells = "".join("<tr><th>" + e(LABELS[a]) + "</th>" + "".join(
            "<td>–</td>" if a == b else
            f"<td>{agree[f].get(f'{a}|{b}', agree[f].get(f'{b}|{a}')):.0%}</td>"
            for b in ms) + "</tr>" for a in ms)
        body.append(f"<h2>{e(f)}</h2><h3>How closely the outputs agree</h3>"
                    "<p class='note'>Letter-level similarity between models. Two models can "
                    "agree and both be wrong, so this is not accuracy.</p>"
                    "<div class='scroll'><table><tr><th></th>"
                    + "".join(f"<th>{e(LABELS[m])}</th>" for m in ms)
                    + f"</tr>{cells}</table></div><h3>Outputs</h3><div class='cols'>")
        if f in refs:
            body.append(f"<section class='ref'><h4>Your transcript</h4><p>{e(refs[f])}</p></section>")
        for m in ms:
            body.append(f"<section><h4>{e(LABELS[m])}</h4><p>{e(by[m, f]['text'])}</p></section>")
        body.append("</div>")

    REFS.mkdir(parents=True, exist_ok=True)
    (OUT / "comparison.html").write_text(f"""<!DOCTYPE html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Speech model comparison</title>
<style>
:root{{color-scheme:light dark;--line:light-dark(#d5d8dc,#41464c);--soft:light-dark(#f4f6f7,#22262a)}}
body{{font:16px/1.6 "Segoe UI","Nirmala UI",system-ui,sans-serif;max-width:1200px;margin:auto;padding:32px 20px}}
h1{{margin:0}}h2{{margin-top:40px}}.scroll{{overflow-x:auto}}
table{{border-collapse:collapse;font-variant-numeric:tabular-nums}}
th,td{{border-bottom:1px solid var(--line);padding:8px 14px;text-align:right}}
th:first-child{{text-align:left;white-space:nowrap}}
.note{{font-size:14px;opacity:.8;max-width:75ch}}.warn,.ref{{background:var(--soft);padding:12px 16px}}
.cols{{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:24px}}
section h4{{margin:0 0 6px}}section p{{margin:0;font-size:17px;line-height:1.8}}
</style><h1>Speech model comparison</h1>
<p class="note">Made and stored on this computer. It contains full transcripts, so protect it like the recordings.</p>
{''.join(body)}</html>""", encoding="utf-8")
    (OUT / "summary.json").write_text(json.dumps(
        {"models": summary, "agreement": agree, "references": sorted(refs),
         "corrected_places": spot_scores},
        indent=1), encoding="utf-8")
    for x in summary:
        print(LABELS[x["model"]], {k: x.get(k) for k in (
            "wer", "cer", "seconds_per_audio_second", "peak_memory_mb")},
            "corrected places:", spot_scores.get(x["model"]))
    print(f"Report: {OUT / 'comparison.html'}")


def main():
    p = argparse.ArgumentParser(description="Compare local speech models")
    sub = p.add_subparsers(required=True)
    for name, func in (("run", run), ("worker", worker)):
        q = sub.add_parser(name)
        if name == "worker":
            q.add_argument("model", choices=LABELS)
        else:
            q.add_argument("--models", nargs="+", choices=LABELS)
        q.add_argument("paths", nargs="+")
        q.add_argument("--language", default="ta", choices=["ta", "en", "mix"])
        q.add_argument("--repeats", type=int, default=2)
        q.set_defaults(func=func)
    sub.add_parser("report").set_defaults(func=report)
    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
