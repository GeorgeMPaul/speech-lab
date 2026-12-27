"""
The first start of the installed version (Setup.exe or the Mac app): the first account
and the speech models, on the page setup.html.

Only whoever started Speech Elf on this computer can use it. installer/start.py makes
up a new key each time, gives it to this program and opens the page with it. Without
that key, as with run.bat, none of this exists.
"""

import ctypes
import hashlib
import hmac
import os
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

import auth
import places

TOKEN = os.environ.pop("SPEECH_ELF_SETUP_KEY", "")
PATHS = {"/setup.html", "/setup.js", "/api/setup", "/api/setup/account",
         "/api/setup/account/confirm", "/api/setup/download"}

HF = "https://huggingface.co/{}/resolve/{}/{}"
_LARGE = "Systran/faster-whisper-large-v3", "edaa852ec7e145841d8ffdb056a99866b5f0a478"
_MEDIUM = "Systran/faster-whisper-medium", "08e178d48790749d25932bbc082711ddcfdfbc4f"
_SMALL = "Systran/faster-whisper-small", "536b0662742c02347bc0e980a01041f333bce120"
_TAMIL = "OpenVoiceOS-Model-Exports/ai4bharat-indicconformer-ta-onnx", "10e43940d12106763c3aebe1922b70d37fc0c6fd"
_WHO = "csukuangfj/sherpa-onnx-pyannote-segmentation-3-0", "9403a6902bb58e3d5ae8c7e77c3422de279db2e0"
_RELEASE = "https://github.com/GeorgeMPaul/speech-lab/releases/download/models-1/whisper-verbatim-en."
_SMALL_WORDS = ("fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
                "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913")


def _hf(source, *files):
    return [(HF.format(*source, name), name, size, sha) for name, size, sha in files]


# folder: [(address, file, bytes, SHA-256)]. A file with another hash is thrown away.
MODELS = {
    "whisper-large": _hf(
        _LARGE,
        ("config.json", 2394, "a9306624f5ec14270a014b647e5c316b6e03a662c369758d1b90697a7b0655b9"),
        ("preprocessor_config.json", 340, "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711"),
        ("tokenizer.json", 2480617, "6d8cbd7cd0d8d5815e478dac67b85a26bbe77c1f5e0c6d76d1ce2abc0e5f21ca"),
        ("vocabulary.json", 1068114, "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1"),
        ("model.bin", 3087284237, "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1")),
    "whisper-medium": _hf(
        _MEDIUM,
        ("config.json", 2257, "3622a2ddc41ec0e0fd4e68c13c6830f03b90c38d89aaad184de02c8c642cf807"),
        ("tokenizer.json", 2203239, _SMALL_WORDS[0]),
        ("vocabulary.txt", 459861, _SMALL_WORDS[1]),
        ("model.bin", 1527906378, "9b45e1009dcc4ab601eff815b61d80e60ce3fd8c74c1a14f4a282258286b51ae")),
    "whisper-small": _hf(
        _SMALL,
        ("config.json", 2370, "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828"),
        ("tokenizer.json", 2203239, _SMALL_WORDS[0]),
        ("vocabulary.txt", 459861, _SMALL_WORDS[1]),
        ("model.bin", 483546902, "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671")),
    "indic-conformer-ta": _hf(
        _TAMIL,
        ("config.json", 119, "4bfb1d53736f8b675b784d6ece61f5b8e7ae73ca2c0ed4c232e9135ac44ab909"),
        ("vocab.txt", 3042, "f5a7955261f7eb7156521eecaf17a89521a507d2b740a3a60a2e6f6fb9b3ad36"),
        ("model.onnx", 685514, "3ed6bfab7afc58a7b6924c6f45c060c75e7d45172dd624e51c38482f882514cc"),
        ("model.onnx_data", 481381380, "abdbaeb8976b3945c475c6a0d8a285c1b276e03381d89b76c83bc1b526ed7997")),
    "speakers": [
        (HF.format(*_WHO, "model.onnx"), "segmentation.onnx", 5992913,
         "220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079"),
        ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
         "wespeaker_en_voxceleb_resnet34_LM.onnx", "voices.onnx", 26530589,
         "ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b")],
    "whisper-verbatim-en": [
        (_RELEASE + name, name, size, sha) for name, size, sha in (
            ("config.json", 1405, "c805eff43fc2a1d00d5cfa315e4b2230895f34994257c185959808a116e7c4f0"),
            ("preprocessor_config.json", 340, "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711"),
            ("tokenizer.json", 3930645, "5c1bf30c9e716e1477bedef846b01be0013daecb89e9e3ef7ab89b23c178df1b"),
            ("vocabulary.json", 1068114, "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1"),
            ("model.bin", 814054531, "c16792de50fa73cde9531683e3df9767cce989fe9639b7d8bbad4da5d8fb39d5"))],
}
NAMES = {"whisper-large": "Whisper large", "whisper-medium": "Whisper medium",
         "whisper-small": "Whisper small", "indic-conformer-ta": "Informal Tamil",
         "speakers": "Telling speakers apart", "whisper-verbatim-en": "Verbatim English"}
ALWAYS = ("indic-conformer-ta", "speakers", "whisper-verbatim-en")
# size: gigabytes of memory in the computer from which it is advised
WHISPER = {"large": 15, "medium": 7, "small": 0}


def _key(request: Request) -> None:
    given = request.headers.get("x-setup-key", "")
    if not (TOKEN and hmac.compare_digest(given.encode(), TOKEN.encode())):
        raise HTTPException(403, "Open this page from the Speech Elf window.")


router = APIRouter(dependencies=[Depends(_key)], prefix="/api/setup")


def is_here(name: str) -> bool:
    return all((places.MODELS / name / file).is_file() for _, file, _, _ in MODELS[name])


def _bytes(names) -> int:
    """How much is still to be downloaded."""
    return sum(size for name in names for _, file, size, _ in MODELS[name]
               if not (places.MODELS / name / file).is_file())


def _memory_gb() -> float:
    try:
        if sys.platform == "win32":
            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "free", "a", "b", "c", "d", "e")]
            status = Status(length=ctypes.sizeof(Status))
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            return status.total / 1024 ** 3
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3
    except (OSError, ValueError, AttributeError):
        return 8.0


# ---------- the download ----------

_state = {"running": False, "done": 0, "total": 0, "now": "", "problems": []}
_lock = threading.Lock()


def _fetch(address: str, target, size: int, sha: str) -> None:
    """Download one file, going on where an earlier try stopped."""
    part = target.with_name(target.name + ".part")
    for attempt in range(6):
        have = part.stat().st_size if part.exists() else 0
        if have > size:
            part.unlink()
            have = 0
        before = _state["done"]
        try:
            if have < size:
                ask = urllib.request.Request(address, headers={"User-Agent": "speech-elf"})
                if have:
                    ask.add_header("Range", f"bytes={have}-")
                with urllib.request.urlopen(ask, timeout=60) as r:
                    going_on = r.status == 206
                    _state["done"] = before + (have if going_on else 0)
                    with open(part, "ab" if going_on else "wb") as f:
                        while chunk := r.read(1024 * 1024):
                            f.write(chunk)
                            _state["done"] += len(chunk)
            else:
                _state["done"] = before + have
            if part.stat().st_size < size:
                raise OSError("the connection was lost")
            with open(part, "rb") as f:
                found = hashlib.file_digest(f, "sha256").hexdigest()
            if found != sha:
                part.unlink()
                raise OSError("the file was damaged on the way")
            os.replace(part, target)
            return
        except urllib.error.HTTPError as e:
            _state["done"] = before
            if e.code in (404, 410) or attempt == 5:
                raise
        except OSError as e:
            _state["done"] = before
            if getattr(e, "errno", None) == 28 or attempt == 5:  # the disk is full
                raise
        time.sleep(2 ** attempt)


def _download(names: list[str]) -> None:
    try:
        for name in names:
            _state["now"] = NAMES[name]
            before, todo = _state["done"], _bytes([name])
            try:
                folder = places.MODELS / name
                folder.mkdir(parents=True, exist_ok=True)
                for address, file, size, sha in MODELS[name]:
                    if not (folder / file).is_file():
                        _fetch(address, folder / file, size, sha)
            except OSError as e:
                why = ("The disk is full." if getattr(e, "errno", None) == 28 else
                       "It isn't available at the moment." if isinstance(e, urllib.error.HTTPError)
                       else "Check the internet connection, then try again.")
                _state["problems"].append(f"{NAMES[name]} could not be downloaded. {why}")
                _state["done"] = before + todo
    finally:
        _state.update(running=False, now="")


# ---------- what the page asks for ----------

class First(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=auth.MAX_PASSWORD)


class Confirm(BaseModel):
    id: str = Field(max_length=64)
    code: str = Field(max_length=16)


class Choice(BaseModel):
    whisper: str = Field(max_length=16)


@router.get("")
def status():
    memory = _memory_gb()
    places.MODELS.mkdir(parents=True, exist_ok=True)
    return {
        "account": auth.anyone_can_sign_in(),
        "memory_gb": round(memory),
        "free": shutil.disk_usage(places.MODELS).free,
        "advised": next(size for size, least in WHISPER.items() if memory >= least),
        "whisper": {size: {"here": is_here(f"whisper-{size}"),
                           "bytes": _bytes([f"whisper-{size}", *ALWAYS])} for size in WHISPER},
        "missing": [NAMES[name] for name in ALWAYS if not is_here(name)],
        "download": dict(_state),
    }


@router.post("/account")
def first_account(req: First):
    if auth.anyone_can_sign_in():
        raise HTTPException(409, "There is an account already. Sign in, or ask for one.")
    return auth.start_request(req.username.strip(), req.password, "127.0.0.1")


@router.post("/account/confirm")
def confirm_first_account(req: Confirm):
    auth.confirm_first(req.id, req.code)
    return {"ok": True}


@router.post("/download")
def download(req: Choice):
    if req.whisper not in WHISPER:
        raise HTTPException(400, "Choose large, medium or small.")
    names = [n for n in (*ALWAYS, f"whisper-{req.whisper}") if not is_here(n)]
    total = _bytes(names)
    with _lock:
        if _state["running"]:
            return dict(_state)
        if shutil.disk_usage(places.MODELS).free < total + 1024 ** 3:
            raise HTTPException(400, f"There isn't enough room. This needs {total / 1e9 + 1:.0f} GB free.")
        _state.update(running=True, done=0, total=total, now="", problems=[])
    threading.Thread(target=_download, args=(names,), daemon=True).start()
    return dict(_state)
