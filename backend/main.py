"""
Speech Elf — FastAPI backend.

Endpoints:
    GET  /api/health        — model/engine status
    GET  /api/models        — speech models and which are downloaded
    POST /api/transcribe    — multipart audio upload → transcript JSON
    POST /api/audio         — multipart audio upload → the kept parts as MP3 or WAV
    POST /api/transcript/pdf — {items} → PDF, for downloading transcripts
    POST /api/ipa           — {text, language} → IPA JSON
    GET  /api/ocr/capabilities — installed OCR engines, languages, presets
    POST /api/ocr           — multipart document upload → streaming OCR NDJSON
    POST /api/ocr/pdf       — multipart document upload → searchable PDF
    POST /api/login         — {username, password, code} → session cookie
    POST /api/request       — ask for an account or a reset; /confirm finishes it
    GET  /api/people        — approver only: who is waiting; POST /decide
    POST /api/people/check  — approver only: fetch requests made on the website
    POST /api/vault         — store my locked data key (see frontend/vault.js)
    POST /api/logout        — clears the session cookie
    GET  /api/me            — current logged-in user
    GET  /                  — serves the frontend (login page: /login.html)

Run:
    uvicorn main:app --host 127.0.0.1 --port 8000
"""

import asyncio
import json
import os
import re
import shutil
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.datastructures import Headers, MutableHeaders

import auth
import first_start
import ipa
import media
import morphology
import ocr
import pdf
import tanglish
import speakers
import transcription
import website

# Audio + video containers. faster-whisper decodes via PyAV, which extracts
# the audio track from video files automatically — no separate ffmpeg step.
ALLOWED_EXTENSIONS = {
    # audio
    ".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".opus", ".wma", ".amr",
    # video (audio is extracted)
    ".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v", ".3gp", ".wmv",
    ".mpeg", ".mpg", ".flv", ".ts",
}
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "200"))

# Documents for the OCR tab: PDFs plus every common page-image format.
OCR_EXTENSIONS = ocr.ALLOWED_EXTENSIONS

# An upload is on disk only while it is being processed. All temporary files go
# in this folder, so anything a crash left behind is deleted at the next start.
WORK_DIR = Path(tempfile.gettempdir()) / "speech-elf-work"
tempfile.tempdir = str(WORK_DIR)
WORK_DIR.mkdir(exist_ok=True)
MAX_OCR_MB = int(os.environ.get("MAX_OCR_MB", "100"))

# Login. Only people in users.json (managed with `python backend/auth.py`) get
# in. With no accounts, or a damaged file, everyone is refused.
#
# Paths reachable without a session — signing in and asking for an account.
PUBLIC_PATHS = {"/login.html", "/account.html", "/styles.css", "/vault.js", "/favicon.ico",
                "/theme.js", "/login.js", "/account.js",
                "/api/login", "/api/request", "/api/request/confirm",
                "/fonts/parisienne-latin-ext.woff2", "/fonts/parisienne-latin.woff2",
                "/fonts/quicksand-latin-ext.woff2", "/fonts/quicksand-latin.woff2"}
if first_start.TOKEN:  # only the installed version, only from this computer: see first_start.py
    PUBLIC_PATHS |= first_start.PATHS
MB = 1024 * 1024
MAX_PUBLIC_BYTES = 4096   # largest body accepted from someone not signed in
PUBLIC_BODY_SECONDS = 10  # and the time they get to send it
MAX_BODY_BYTES = MB       # signed in, when no file is sent

# Requests that carry a file, and the most each may send. These are also the slow
# ones, so one person, or one stolen login, can't take up the whole computer.
DICTATION_MAX_MB = int(os.environ.get("DICTATION_MAX_MB", "25"))
UPLOAD_PATHS = {
    "/api/transcribe": (MAX_UPLOAD_MB + 1) * MB,
    "/api/audio": (MAX_UPLOAD_MB + 1) * MB,
    "/api/dictate": (DICTATION_MAX_MB + 1) * MB,
    "/api/ocr": (MAX_OCR_MB + 1) * MB,
    "/api/ocr/pdf": (MAX_OCR_MB + 1) * MB,
}
JOBS_EACH, JOBS_ALL = 3, 8

# The names this app answers to: this computer and its private Tailscale address.
# Anything else is another website trying to pass itself off as this one.
HOSTS = {"localhost", "127.0.0.1", "[::1]"} | {
    h.strip().lower() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()}

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=(), payment=(), usb=()",
    # Only this app's own script files run. Text from a document or a recording
    # can't become a script, and pages may only talk to this server.
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "font-src 'self'; img-src 'self' data: blob:; "
        "media-src 'self' blob:; connect-src 'self'; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
}


def is_https(scope, headers: Headers) -> bool:
    return scope.get("scheme") == "https" or headers.get("x-forwarded-proto") == "https"


def cookie_name(https: bool, name: str = auth.SESSION_COOKIE) -> str:
    # Browsers only accept a __Host- cookie over HTTPS and from this exact site.
    return "__Host-" + name if https else name


def from_internet(headers: Headers) -> bool:
    """Tailscale marks visitors from the open internet (Funnel) and removes any
    such mark a visitor sends. Cloudflare's tunnel has its own."""
    return "tailscale-funnel-request" in headers or "cf-ray" in headers \
        or "cf-connecting-ip" in headers


_jobs: dict[str, int] = {}  # username → files being worked on now
_jobs_lock = threading.Lock()


@contextmanager
def _job(user: str):
    """Yields a problem to report, or None when there is room."""
    with _jobs_lock:
        if _jobs.get(user, 0) >= JOBS_EACH:
            problem = "You already have several files in progress. Wait for one to finish."
        elif sum(_jobs.values()) >= JOBS_ALL:
            problem = "Speech Elf is busy with other files. Try again in a few minutes."
        else:
            problem = None
            _jobs[user] = _jobs.get(user, 0) + 1
    try:
        yield problem
    finally:
        if problem is None:
            with _jobs_lock:
                _jobs[user] -= 1
                if not _jobs[user]:
                    del _jobs[user]


class SessionAuthMiddleware:
    """Pure-ASGI session-cookie auth.

    Implemented as raw ASGI (not BaseHTTPMiddleware) on purpose: BaseHTTP
    middleware buffers responses, which would break the live-streaming
    transcript. This passes the stream straight through.

    The checks happen before the request body is read, so a stranger's upload
    is never received. Unauthenticated page loads are redirected to
    /login.html; API calls get a 401 JSON.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":  # no websockets here
            await send({"type": "websocket.close", "code": 1008})
            return

        path = scope.get("path", "")
        headers = Headers(scope=scope)
        https = is_https(scope, headers)
        token = Request(scope).cookies.get(cookie_name(https), "")

        async def guarded_send(message):
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    out[name] = value
                if https:
                    out["Strict-Transport-Security"] = "max-age=31536000"
                if path.startswith("/api/"):
                    out["Cache-Control"] = "no-store"
            elif token and path not in PUBLIC_PATHS:
                auth.touch_session(token)
            await send(message)

        refusal = self._refusal(scope, path, headers, token)
        if refusal:
            await refusal(scope, receive, guarded_send)
        elif path in PUBLIC_PATHS and scope["method"] not in ("GET", "HEAD"):
            await self._small(scope, receive, guarded_send)
        elif path in UPLOAD_PATHS and scope["method"] == "POST":
            await self._upload(scope, receive, guarded_send, auth.verify_session(token))
        else:
            await self.app(scope, receive, guarded_send)

    async def _small(self, scope, receive, send):
        """Take a stranger's short message whole, so none can be sent for ever."""
        body, more = b"", True
        try:
            async with asyncio.timeout(PUBLIC_BODY_SECONDS):
                while more:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    body += message.get("body", b"")
                    more = message.get("more_body", False)
        except TimeoutError:
            await _refuse(408, "That took too long.")(scope, receive, send)
            return
        given = False

        async def replay():
            nonlocal given
            if given:
                return await receive()
            given = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)

    async def _upload(self, scope, receive, send, user):
        with _job(user or "") as problem:
            if problem:
                await _refuse(429, problem)(scope, receive, send)
                return
            files = scope["speech_elf_files"] = []
            try:
                await self.app(scope, receive, send)
            finally:
                # The handlers delete their file. This is for a visitor who leaves
                # just before the work starts, when that would never happen.
                for name in files:
                    _delete(name)

    @staticmethod
    def _refusal(scope, path, headers, token):
        """The response that turns this request away, or None to let it in."""
        host = headers.get("host", "").lower()
        if re.sub(r":\d+$", "", host) not in HOSTS and not re.fullmatch(
                r"[a-z0-9-]+\.[a-z0-9-]+\.ts\.net(:\d+)?", host):
            return _refuse(400, "Speech Elf does not answer at this address.")
        if from_internet(headers) and not auth.PUBLIC_FILE.exists():
            return _refuse(403, "Speech Elf is private. Public access is turned off.")
        if scope["method"] not in ("GET", "HEAD"):
            origin = headers.get("origin")
            if headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none") or (
                    origin is not None and urlsplit(origin).netloc.lower() != host):
                return _refuse(403, "Request came from another site.")
            limit = (MAX_PUBLIC_BYTES if path in PUBLIC_PATHS
                     else UPLOAD_PATHS.get(path, MAX_BODY_BYTES))
            size = headers.get("content-length", "0" if path not in PUBLIC_PATHS
                               and "transfer-encoding" not in headers else "")
            if not (size.isascii() and size.isdecimal()):
                return _refuse(411, "Bad request.")
            too_big = len(size) > 15 or int(size) > limit
        else:
            too_big = False
        if path not in PUBLIC_PATHS and not auth.verify_session(token):
            if path.startswith("/api/"):
                return _refuse(401, "Not logged in.")
            return RedirectResponse("/login.html", status_code=302)
        if too_big:
            return _refuse(413, "Bad request." if path in PUBLIC_PATHS
                           else f"That is too large. The limit is {limit // MB} MB.")
        return None


def _refuse(status: int, why: str) -> JSONResponse:
    # The body was not read, so the connection can't be used again.
    return JSONResponse({"detail": why}, status_code=status, headers={"Connection": "close"})


def _delete(name: str) -> None:
    try:
        os.unlink(name)
    except OSError:
        pass  # already gone, or still open: whoever has it open deletes it


# A folder on this computer, as it can appear in another program's error message.
_PATHS = re.compile(r"[A-Za-z]:[\\/][^'\"\n:*?<>|]*|(?<![\w:/.])/(?:[\w.@+-]+/)+[\w.@+-]*")


def problem_text(e: Exception) -> str:
    """An error for the person, without details of this computer."""
    if isinstance(e, (ValueError, RuntimeError)):
        return _PATHS.sub("(file)", str(e))[:600]
    print(f"Problem: {type(e).__name__}", flush=True)  # the kind only, never contents
    return "Something went wrong with this file or text. Try again, or try another one."


app = FastAPI(title="Speech Elf", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionAuthMiddleware)
if first_start.TOKEN:
    app.include_router(first_start.router)


class LoginRequest(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=auth.MAX_PASSWORD)
    code: str = Field(max_length=16)


@app.exception_handler(auth.LoginError)
def _login_error(request: Request, e: auth.LoginError):
    return JSONResponse(
        {"detail": e.message}, status_code=e.status,
        headers={"Retry-After": str(e.retry_after)} if e.retry_after else None,
    )


def visitor(request: Request) -> tuple[str, bool]:
    """(address, came from outside this computer). The address is the one Tailscale
    passes on, which replaces any that the visitor sends. No other header counts:
    a visitor could make one up."""
    address = request.client.host if request.client else "unknown"
    return address, from_internet(request.headers) or address not in ("127.0.0.1", "::1")


def current_user(request: Request) -> str:
    https = is_https(request.scope, request.headers)
    user = auth.verify_session(request.cookies.get(cookie_name(https), ""))
    if not user:
        raise HTTPException(401, "Not logged in.")
    return user


def current_admin(request: Request) -> str:
    user = current_user(request)
    if not auth.is_admin(user):
        raise HTTPException(403, "Only the person who approves accounts can do this.")
    return user


@app.post("/api/login")
def login(req: LoginRequest, request: Request):
    https = is_https(request.scope, request.headers)
    device_cookie = cookie_name(https, auth.DEVICE_COOKIE)
    username, token = auth.login(
        req.username.strip(), req.password, req.code, *visitor(request),
        device=request.cookies.get(device_cookie, "")[:200])
    # Replace, rather than add to, any session this browser already had.
    auth.end_session(request.cookies.get(cookie_name(https), ""))
    # The locked data key; only this person's password or recovery key opens it.
    vault = auth.load_users().get(username, {}).get("vault")
    resp = JSONResponse({"username": username, "vault": vault})
    # No max_age: the browser drops the cookie when it closes.
    resp.set_cookie(
        cookie_name(https), token, path="/", httponly=True, samesite="lax", secure=https
    )
    # Not a login: see auth.py.
    resp.set_cookie(
        device_cookie, auth.new_device(username), path="/", httponly=True,
        samesite="strict", secure=https, max_age=auth.DEVICE_DAYS * 86400)
    return resp


@app.post("/api/logout")
def logout(request: Request):
    https = is_https(request.scope, request.headers)
    auth.end_session(request.cookies.get(cookie_name(https), ""))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(
        cookie_name(https), path="/", httponly=True, samesite="lax", secure=https
    )
    return resp


@app.get("/api/me")
def me(request: Request):
    user = current_user(request)
    https = is_https(request.scope, request.headers)
    out = {"username": user, "auth": True, "admin": auth.is_admin(user),
           "before": auth.session_before(request.cookies.get(cookie_name(https), ""))}
    if out["admin"]:
        out["waiting"] = len(auth.load_requests())
        out["warning"] = auth.warnings()["now"]
    return out


class AccountRequest(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=auth.MAX_PASSWORD)


class ConfirmRequest(BaseModel):
    id: str = Field(max_length=64)
    code: str = Field(max_length=16)


class Decision(BaseModel):
    id: str = Field(max_length=64)
    approve: bool
    code: str = Field("", max_length=32)


class LockedKey(BaseModel):
    salt: str = Field(max_length=100)
    iv: str = Field(max_length=100)
    data: str = Field(max_length=200)


class VaultKeys(BaseModel):
    password: LockedKey
    recovery: LockedKey


@app.post("/api/request")
def ask_for_account(req: AccountRequest, request: Request):
    return auth.start_request(req.username.strip(), req.password, visitor(request)[0])


@app.post("/api/request/confirm")
def confirm_account(req: ConfirmRequest):
    return {"approval_code": auth.confirm_request(req.id, req.code)}


@app.get("/api/people")
def people(request: Request):
    current_admin(request)
    return {**auth.people(), "open": auth.requests_open(), "warnings": auth.warnings(),
            "public": auth.PUBLIC_FILE.exists(), "backup": auth.backup_status()}


@app.post("/api/people/decide")
def decide(req: Decision, request: Request):
    admin = current_admin(request)
    return {"username": auth.decide_request(req.id, req.approve, req.code, admin)}


class PersonChoice(BaseModel):
    username: str = Field(max_length=64)


class OpenChoice(BaseModel):
    open: bool


@app.post("/api/people/remove")
def remove_person(req: PersonChoice, request: Request):
    admin = current_admin(request)
    if req.username == admin:
        raise HTTPException(400, "You can't remove yourself here.")
    if not auth.remove_user(req.username):
        raise HTTPException(404, "There is no such person.")
    auth._log("REMOVED", req.username, f"by:{admin}")
    return {"ok": True}


@app.post("/api/people/sign-out-all")
def sign_everyone_out(request: Request):
    return {"count": auth.end_all_sessions(current_admin(request))}


@app.post("/api/people/requests")
def open_or_close_requests(req: OpenChoice, request: Request):
    auth.set_requests_open(req.open, current_admin(request))
    return {"open": req.open}


@app.post("/api/people/check")
def check_website(request: Request):
    current_admin(request)
    try:
        return {"on": website.enabled(), "new": website.collect()}
    except website.WebsiteError as e:
        return {"on": True, "new": 0, "problem": str(e)}


@app.post("/api/vault")
def save_vault(req: VaultKeys, request: Request):
    auth.set_vault(current_user(request), req.model_dump())
    return {"ok": True}


@app.on_event("startup")
def _clear_leftovers():
    for item in WORK_DIR.iterdir():
        if item.is_dir():
            shutil.rmtree(item, ignore_errors=True)
        else:
            try:
                item.unlink()
            except OSError:
                pass  # in use


@app.on_event("startup")
def _back_up_accounts():
    if auth.USERS_FILE.exists():
        auth.back_up_users()


@app.on_event("startup")
def _watch_website():
    website.start()


@app.on_event("startup")
def _warmup_model():
    """Optionally pre-load a Whisper model at startup so the first real
    transcription doesn't pay the (slow) cold model-load cost — important
    behind Cloudflare, which times out an origin that's silent for ~100s.

    Set WARMUP_MODEL=small|medium|large in config.env to enable. Loading
    happens in a background thread so the server still starts immediately.
    """
    warm = os.environ.get("WARMUP_MODEL", "").strip().lower()
    if warm in ("small", "medium", "large"):
        threading.Thread(
            target=lambda: transcription.get_model(warm), daemon=True
        ).start()


class IPARequest(BaseModel):
    text: str
    language: str = "auto"  # "auto" | "en" | "ta"


class TranscriptText(BaseModel):
    title: str = Field("", max_length=300)
    about: str = Field("", max_length=20000)
    text: str
    tanglish: str = ""


class PdfRequest(BaseModel):
    items: list[TranscriptText] = Field(min_length=1, max_length=500)


class MorphologyRequest(BaseModel):
    text: str
    language: str = "auto"        # "auto" | "en" | "ta"
    tamil_engine: str = "stanza"  # "stanza" | "thamizhi"
    leave_out: bool = True        # fillers, repeats and broken-off words


@app.get("/api/health")
def health():
    espeak_ok, espeak_error = True, None
    try:
        ipa._get_backend("en")
    except Exception as e:
        espeak_ok, espeak_error = False, problem_text(e)
    try:
        import thamizhi
        thamizhi_status = thamizhi.is_available()
        thamizhi_status.pop("flookup", None)
    except Exception as e:
        thamizhi_status = {"ok": False, "reason": problem_text(e)}
    try:
        ocr_status = ocr.is_available()
    except Exception as e:
        ocr_status = {"ok": False, "reason": problem_text(e)}
    return {
        "status": "ok" if espeak_ok else "degraded",
        "whisper_model": transcription.MODEL_SIZE,
        "whisper_loaded": transcription.is_loaded(),
        "espeak_ok": espeak_ok,
        "espeak_error": espeak_error,
        "thamizhi": thamizhi_status,
        "ocr": ocr_status,
    }


@app.get("/api/models")
def models():
    """Speech models for the dropdown, and whether each is on this machine."""
    return {"models": transcription.model_status(), "speakers": speakers.is_downloaded()}


@app.post("/api/ipa")
def convert_ipa(req: IPARequest):
    text = req.text.strip()
    if not text:
        raise HTTPException(400, "Text is empty.")
    if len(text) > 20000:
        raise HTTPException(400, "Text too long (max 20,000 characters).")
    try:
        result = ipa.to_ipa(text, req.language)
        # Add a readable Tanglish romanization when the text is Tamil.
        if tanglish.has_tamil(text):
            result["tanglish"] = tanglish.to_tanglish(text)
        return result
    except ValueError as e:
        raise HTTPException(400, problem_text(e))
    except Exception as e:
        # e.g. eSpeak NG missing — surface a readable message as JSON
        raise HTTPException(500, problem_text(e))


@app.post("/api/transcript/pdf")
def transcript_pdf(req: PdfRequest, request: Request):
    with _job(current_user(request)) as problem:
        if problem:
            raise HTTPException(429, problem)
        try:
            data = pdf.make_pdf([item.model_dump() for item in req.items])
        except Exception as e:
            raise HTTPException(500, problem_text(e))
    return Response(data, media_type="application/pdf")


# Plain `def` (not async) → threadpool, so the (possibly slow) first-time
# model load/download doesn't block the event loop.
@app.post("/api/morphology")
def analyze_morphology(req: MorphologyRequest):
    text = req.text.strip()
    if not text:
        raise HTTPException(400, "Text is empty.")
    if len(text) > 50000:
        raise HTTPException(400, "Text too long (max 50,000 characters).")
    if req.tamil_engine not in ("stanza", "thamizhi"):
        raise HTTPException(400, "tamil_engine must be 'stanza' or 'thamizhi'.")
    try:
        return morphology.analyze(text, req.language, req.tamil_engine, req.leave_out)
    except ValueError as e:
        raise HTTPException(400, problem_text(e))
    except Exception as e:
        # e.g. model download failed, or Foma missing for ThamizhiMorph —
        # surface a readable message the UI can display.
        raise HTTPException(500, problem_text(e))


def _parse_parts(starts: str, ends: str) -> list | None:
    """"2,14" and "8," → [(2, 8), (14, None)]; the last part may have no end."""
    if not starts.strip() and not ends.strip():
        return None
    try:
        firsts = [float(s or 0) for s in starts.split(",")]
        lasts = [float(s) if s.strip() else None for s in ends.split(",")]
        if len(firsts) != len(lasts) or len(firsts) > 500 or None in lasts[:-1]:
            raise ValueError
        at = 0
        for first, last in zip(firsts, lasts):
            # Written so that "nan" and "inf" are refused too.
            if not at <= first < (float("inf") if last is None else last) or last == float("inf"):
                raise ValueError
            at = last
    except ValueError:
        raise HTTPException(400, "The parts of the recording must be in order, and each must "
                                 "end after it starts.")
    return list(zip(firsts, lasts))


def _recording_type(file: UploadFile) -> str:
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            400,
            f"Unsupported file type '{ext}'. "
            f"Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )
    return ext


def _save_recording(request: Request, file: UploadFile, ext: str) -> str:
    """The upload as a file in WORK_DIR, deleted at the latest when the request ends."""
    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
        request.scope["speech_elf_files"].append(tmp.name)
        size = 0
        while chunk := file.file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_UPLOAD_MB * 1024 * 1024:
                tmp.close()
                os.unlink(tmp.name)
                raise HTTPException(413, f"File exceeds {MAX_UPLOAD_MB} MB limit.")
            tmp.write(chunk)
        return tmp.name


@app.post("/api/audio")
def edited_audio(
    request: Request,
    file: UploadFile = File(...),
    kind: str = Form("mp3"),
    start: str = Form("", max_length=10000),
    end: str = Form("", max_length=10000),
):
    """The kept parts of a recording, joined in one audio file."""
    if kind not in media.SAVE_AS:
        raise HTTPException(400, "kind must be 'mp3' or 'wav'.")
    ext = _recording_type(file)
    parts = _parse_parts(start, end)
    path = _save_recording(request, file, ext)
    with tempfile.NamedTemporaryFile(suffix=f".{kind}", delete=False) as tmp:
        request.scope["speech_elf_files"].append(tmp.name)
    try:
        media.save_audio(path, parts, tmp.name, kind)
    except Exception as e:
        raise HTTPException(400 if isinstance(e, ValueError) else 500, problem_text(e))
    # Both files are deleted once this has been sent: see _upload.
    return FileResponse(tmp.name, media_type=media.SAVE_AS[kind][1])


# Plain `def` (not async) so FastAPI runs it in a threadpool — the server
# stays responsive while Whisper crunches the audio. The response is an
# NDJSON stream: one JSON object per line, emitted as transcription proceeds,
# so the client shows the transcript appearing live.
@app.post("/api/transcribe")
def transcribe(
    request: Request,
    file: UploadFile = File(...),
    language: str = Form("auto"),
    model: str = Form("auto"),
    hotwords: str = Form(""),
    verbatim: bool = Form(False),
    people: int = Form(1, ge=0, le=speakers.MOST),
    start: str = Form("", max_length=10000),
    end: str = Form("", max_length=10000),
):
    ext = _recording_type(file)

    lang = None if language in ("auto", "", None) else language
    if lang is not None and lang not in ("en", "ta", "mix"):
        raise HTTPException(400, "language must be 'auto', 'en', 'ta' or 'mix'.")

    hot = hotwords.strip() or None
    if hot and len(hot) > 1000:
        raise HTTPException(400, "Key terms too long (max 1000 characters).")

    if people != 1 and not speakers.is_downloaded():
        raise HTTPException(400, "Speakers can't be told apart yet: the speaker models are not downloaded.")

    parts = _parse_parts(start, end)

    model_choice = None if model in ("auto", "", None) else model
    if model_choice is not None:
        problem = transcription.check_choice(model_choice, lang)
        if problem:
            raise HTTPException(400, problem)

    tmp_path = _save_recording(request, file, ext)

    def event_stream():
        # Emit a byte immediately so proxies (e.g. Cloudflare, which times out
        # an origin that stays silent for ~100s) see a fast response while the
        # model loads. The frontend ignores unknown event types.
        yield json.dumps({"type": "start"}) + "\n"
        try:
            for evt in transcription.transcribe_stream(
                tmp_path, language=lang, model=model_choice, hotwords=hot,
                parts=parts, verbatim=verbatim, people=people,
            ):
                if evt["type"] == "segment":  # times in the whole recording
                    evt["start"] = round(media.time_in_recording(evt["start"], parts), 2)
                    evt["end"] = round(media.time_in_recording(evt["end"], parts, True), 2)
                if evt["type"] == "done":
                    evt["filename"] = file.filename
                yield json.dumps(evt, ensure_ascii=False) + "\n"
        except Exception as e:  # surface as a stream event, not a dropped connection
            yield json.dumps({"type": "error", "message": problem_text(e)}) + "\n"
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


# Live dictation: the browser records short mic clips (cut at pauses) and
# POSTs each one here. Speed matters more than absolute accuracy, so a fast
# model is used by default (override with DICTATION_MODEL=small|medium|large).
DICTATION_MODEL = os.environ.get("DICTATION_MODEL", "small")


@app.post("/api/dictate")
def dictate(
    request: Request,
    file: UploadFile = File(...),
    language: str = Form("auto"),
    hotwords: str = Form(""),
):
    ext = Path(file.filename or "").suffix.lower() or ".webm"
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(400, f"Unsupported clip type '{ext}'.")

    lang = None if language in ("auto", "", None) else language
    if lang is not None and lang not in ("en", "ta", "mix"):
        raise HTTPException(400, "language must be 'auto', 'en', 'ta' or 'mix'.")

    hot = hotwords.strip() or None
    if hot and len(hot) > 1000:
        raise HTTPException(400, "Key terms too long (max 1000 characters).")

    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
        request.scope["speech_elf_files"].append(tmp.name)
        size = 0
        while chunk := file.file.read(1024 * 1024):
            size += len(chunk)
            if size > DICTATION_MAX_MB * 1024 * 1024:
                tmp.close()
                os.unlink(tmp.name)
                raise HTTPException(413, f"Clip exceeds {DICTATION_MAX_MB} MB limit.")
            tmp.write(chunk)
        tmp_path = tmp.name

    try:
        result = transcription.transcribe_file(
            tmp_path, language=lang, hotwords=hot,
            model=DICTATION_MODEL if transcription.check_choice(DICTATION_MODEL, lang) is None else None,
        )
        return {
            "text": result.get("text", ""),
            "language": result.get("language"),
            "tanglish": result.get("tanglish", ""),
        }
    except Exception as e:
        raise HTTPException(500, problem_text(e))
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# OCR — digital and scanned documents
# ---------------------------------------------------------------------------


@app.get("/api/ocr/capabilities")
def ocr_capabilities():
    """Which engines/languages are installed, plus presets and defaults.

    The UI calls this on first paint so it can grey out an engine that isn't
    installed and explain exactly how to install it, instead of failing later
    with a stack trace.
    """
    try:
        caps = ocr.capabilities()
    except Exception as e:
        raise HTTPException(500, problem_text(e))
    caps["max_upload_mb"] = MAX_OCR_MB
    return caps


def _save_ocr_upload(request: Request, file: UploadFile) -> tuple[str, str]:
    """Validate the extension/size and spool the upload to a temp file."""
    ext = Path(file.filename or "").suffix.lower()
    if ext not in OCR_EXTENSIONS:
        shown = ext or "(none)"
        raise HTTPException(
            400,
            f"Unsupported document type '{shown}'. "
            f"Allowed: {', '.join(sorted(OCR_EXTENSIONS))}",
        )
    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
        request.scope["speech_elf_files"].append(tmp.name)
        size = 0
        while chunk := file.file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_OCR_MB * 1024 * 1024:
                tmp.close()
                os.unlink(tmp.name)
                raise HTTPException(413, f"Document exceeds {MAX_OCR_MB} MB limit.")
            tmp.write(chunk)
        return tmp.name, ext


def _parse_settings(settings: str) -> dict:
    if not settings.strip():
        return {}
    try:
        parsed = json.loads(settings)
    except json.JSONDecodeError as e:
        raise HTTPException(400, f"settings must be valid JSON: {e}")
    if not isinstance(parsed, dict):
        raise HTTPException(400, "settings must be a JSON object.")
    return parsed


# Plain `def` (not async) so FastAPI runs it in a threadpool — OCR is CPU-bound
# and would otherwise block the event loop. The response is NDJSON: one JSON
# object per line, emitted per page, so a 40-page scan shows progress instead
# of a frozen spinner (and keeps the Cloudflare tunnel from timing out).
@app.post("/api/ocr")
def run_ocr(
    request: Request,
    file: UploadFile = File(...),
    settings: str = Form("{}"),
):
    opts = _parse_settings(settings)
    tmp_path, _ext = _save_ocr_upload(request, file)
    filename = file.filename or "document"

    def event_stream():
        # Flush a byte straight away so proxies see a live response while a
        # first-use model download or a big render is still happening.
        yield json.dumps({"type": "start", "filename": filename}) + "\n"
        try:
            for evt in ocr.process_stream(tmp_path, filename, opts):
                for part, key in ((evt, "message"), (evt.get("page") or {}, "error")):
                    if part.get(key):
                        part[key] = _PATHS.sub("(file)", part[key])
                yield json.dumps(evt, ensure_ascii=False) + "\n"
        except Exception as e:
            yield json.dumps({"type": "error", "message": problem_text(e)}) + "\n"
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


@app.post("/api/ocr/pdf")
def ocr_searchable_pdf(
    request: Request,
    file: UploadFile = File(...),
    settings: str = Form("{}"),
):
    """Same document back, with an invisible, selectable text layer added."""
    opts = _parse_settings(settings)
    tmp_path, _ext = _save_ocr_upload(request, file)
    filename = file.filename or "document"
    stem = Path(filename).stem or "document"
    try:
        data = ocr.searchable_pdf(tmp_path, filename, opts)
    except ValueError as e:
        raise HTTPException(400, problem_text(e))
    except RuntimeError as e:
        raise HTTPException(501, problem_text(e))
    except Exception as e:
        raise HTTPException(500, problem_text(e))
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition":
                f"attachment; filename*=UTF-8''{quote(stem, safe='')}-searchable.pdf"
        },
    )


# Serve the frontend (must be mounted last so /api/* wins).
#
# Use no-store cache headers so updates to index.html / app.js / styles.css are
# always picked up immediately — browsers (and Cloudflare, which otherwise
# caches .js/.css at its edge) won't serve a stale copy. Important whenever the
# app is updated; without it users keep running old JavaScript.
class NoCacheStaticFiles(StaticFiles):
    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-store, must-revalidate"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["Expires"] = "0"
        return resp


FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/", NoCacheStaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
