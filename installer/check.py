"""
Tries out an installed Speech Elf from the first start on: account, model download,
sign-in, and each tool once. Run it with the installed Python, in the installed folder:

    python -s check.py <folder that holds start.py>

It works in a folder of its own, not with the data of the person who runs it, and
downloads about 1 GB there.
"""

import io
import json
import os
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(sys.argv[1]).resolve()
HOME = Path(os.environ.setdefault("SPEECH_ELF_HOME", tempfile.mkdtemp(prefix="speech-elf-check-")))
os.environ.setdefault("SPEECH_ELF_PORT", "8748")
os.environ["SPEECH_ELF_DATA"] = str(HOME)
sys.path[:0] = [str(HERE), str(HERE / "app" / "backend")]

import httpx  # noqa: E402
import start  # noqa: E402

CLIP = "https://raw.githubusercontent.com/openai/whisper/v20250625/tests/jfk.flac"
PASSWORD = "only-for-this-check-7"
problems = []


def check(what: str, ok, found="") -> None:
    print("ok  " if ok else "FAIL", what, found if not ok else "", flush=True)
    if not ok:
        problems.append(what)


def main(web: httpx.Client) -> None:
    import auth
    setup = {"X-Setup-Key": "a-key"}
    check("setup refuses without the key", web.get("/api/setup").status_code == 403)
    if not web.get("/api/setup", headers=setup).json()["account"]:
        draft = web.post("/api/setup/account", headers=setup,
                         json={"username": "checker", "password": PASSWORD}).json()
        (HOME / "check-key").write_text(draft["key"])
        code = auth.totp_code(draft["key"], int(time.time()) // 30)
        done = web.post("/api/setup/account/confirm", headers=setup, json={"id": draft["id"], "code": code})
        check("first account", done.status_code == 200, done.text)

    web.post("/api/setup/download", headers=setup, json={"whisper": "small"}).raise_for_status()
    while (state := web.get("/api/setup", headers=setup).json())["download"]["running"]:
        time.sleep(2)
    # Verbatim English is optional: everything else works without it.
    check("models", state["whisper"]["small"]["here"] and state["missing"] in ([], ["Verbatim English"]),
          state["download"]["problems"])
    print("     not downloaded:", state["missing"], flush=True)

    for _ in range(3):  # a code counts once, so the one from above may be used up
        code = auth.totp_code((HOME / "check-key").read_text(), int(time.time()) // 30)
        done = web.post("/api/login", json={"username": "checker", "password": PASSWORD, "code": code})
        if done.status_code == 200:
            break
        time.sleep(31)
    check("sign in", done.status_code == 200, done.text)

    with urllib.request.urlopen(CLIP) as r:
        clip = r.read()
    for model in ("small", "auto"):
        done = web.post("/api/transcribe", files={"file": ("clip.flac", clip)},
                        data={"language": "en", "model": model, "speakers": "2"})
        check(f"transcribe with {model}", "country" in done.text.lower() and '"error"' not in done.text, done.text[-600:])
    done = web.post("/api/transcribe", files={"file": ("clip.flac", clip)}, data={"language": "ta"})
    check("Tamil model", done.status_code == 200 and '"error"' not in done.text, done.text[-600:])

    for language, text in (("en", "The boy was running."), ("ta", "அவன் வந்தான்")):
        done = web.post("/api/ipa", json={"text": text, "language": language})
        check(f"IPA {language}", done.status_code == 200 and len(done.text) > 20, done.text)
        done = web.post("/api/morphology", json={"text": text, "language": language})
        check(f"morphology {language}", done.status_code == 200, done.text[:600])

    from PIL import Image, ImageDraw, ImageFont
    page = Image.new("RGB", (1200, 400), "white")
    ImageDraw.Draw(page).text((60, 120), "The patient spoke slowly", "black", ImageFont.load_default(72))
    png = io.BytesIO()
    page.save(png, "PNG")
    print("     engines:", json.dumps(web.get("/api/ocr/capabilities").json())[:300], flush=True)
    for address, wanted in (("/api/ocr", b"spoke"), ("/api/ocr/pdf", b"%PDF")):
        done = web.post(address, files={"file": ("page.png", png.getvalue(), "image/png")})
        check(address, done.status_code == 200 and wanted in done.content, done.text[-600:])


app = start.start("a-key")
try:
    began = time.time()
    while not start.answers() and app.poll() is None and time.time() - began < 180:
        time.sleep(0.5)
    check(f"started in {time.time() - began:.0f} s", start.answers())
    if not problems:
        with httpx.Client(base_url=start.ADDRESS, timeout=600) as client:
            main(client)
finally:
    start.stop(app)
    check("stopped", app.poll() is not None)
    if problems:
        print((HOME / "server.log").read_text(encoding="utf-8", errors="replace")[-6000:])
sys.exit(f"{len(problems)} problems" if problems else 0)
