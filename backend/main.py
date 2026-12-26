"""
Speech Elf — FastAPI backend.

Endpoints:
    GET  /api/health        — model/engine status
    GET  /api/models        — speech models and which are downloaded
    POST /api/transcribe    — multipart audio upload → transcript JSON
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

import json
import os
import shutil
import tempfile
import threading
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.datastructures import Headers, MutableHeaders

import auth
import ipa
import morphology
import ocr
import tanglish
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
                "/api/login", "/api/request", "/api/request/confirm",
                "/fonts/parisienne-latin-ext.woff2", "/fonts/parisienne-latin.woff2", "/fonts/quicksand-latin-ext.woff2", "/fonts/quicksand-latin.woff2"}
MAX_PUBLIC_BYTES = 4096  # largest body accepted from someone not signed in

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    # Pages may only talk to this server (the lettering is local too), so
    # a script slipped into a page can't send transcripts elsewhere by fetch.
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; "
        "font-src 'self'; img-src 'self' data: blob:; "
        "media-src 'self' blob:; connect-src 'self'; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
}


def is_https(scope, headers: Headers) -> bool:
    return scope.get("scheme") == "https" or headers.get("x-forwarded-proto") == "https"


def cookie_name(https: bool) -> str:
    # Browsers only accept a __Host- cookie over HTTPS and from this exact site.
    return "__Host-" + auth.SESSION_COOKIE if https else auth.SESSION_COOKIE


class SessionAuthMiddleware:
    """Pure-ASGI session-cookie auth.

    Implemented as raw ASGI (not BaseHTTPMiddleware) on purpose: BaseHTTP
    middleware buffers responses, which would break the live-streaming
    transcript. This passes the stream straight through.

    The check happens before the request body is read, so a stranger's upload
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
            elif token:
                auth.touch_session(token)
            await send(message)

        refusal = self._refusal(scope, path, headers, token)
        await (refusal or self.app)(scope, receive, guarded_send)

    @staticmethod
    def _refusal(scope, path, headers, token):
        """The response that turns this request away, or None to let it in."""
        if scope["method"] not in ("GET", "HEAD") and headers.get(
            "sec-fetch-site", "same-origin"
        ) not in ("same-origin", "none"):
            return JSONResponse({"detail": "Request came from another site."}, status_code=403)
        if path in PUBLIC_PATHS and scope["method"] not in ("GET", "HEAD"):
            size = headers.get("content-length", "")
            if not (size.isdecimal() and int(size) <= MAX_PUBLIC_BYTES):
                return JSONResponse({"detail": "Bad request."}, status_code=413)
        if path in PUBLIC_PATHS or auth.verify_session(token):
            return None
        if path.startswith("/api/"):
            return JSONResponse({"detail": "Not logged in."}, status_code=401)
        return RedirectResponse("/login.html", status_code=302)


app = FastAPI(title="Speech Elf")
app.add_middleware(SessionAuthMiddleware)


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
    """(address, came from outside this computer). Visitors through Cloudflare
    carry its header, and Tailscale's forwarding header sets request.client, so
    neither can pass as someone sitting here."""
    cloudflare = request.headers.get("cf-connecting-ip")
    address = cloudflare or (request.client.host if request.client else "unknown")
    return address, bool(cloudflare) or address not in ("127.0.0.1", "::1")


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
    username, token = auth.login(
        req.username.strip(), req.password, req.code, *visitor(request))
    https = is_https(request.scope, request.headers)
    # Replace, rather than add to, any session this browser already had.
    auth.end_session(request.cookies.get(cookie_name(https), ""))
    # The locked data key; only this person's password or recovery key opens it.
    vault = auth.load_users().get(username, {}).get("vault")
    resp = JSONResponse({"username": username, "vault": vault})
    # No max_age: the browser drops the cookie when it closes.
    resp.set_cookie(
        cookie_name(https), token, path="/", httponly=True, samesite="lax", secure=https
    )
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
    out = {"username": user, "auth": True, "admin": auth.is_admin(user)}
    if out["admin"]:
        out["waiting"] = len(auth.load_requests())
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
    return auth.people()


@app.post("/api/people/decide")
def decide(req: Decision, request: Request):
    admin = current_admin(request)
    return {"username": auth.decide_request(req.id, req.approve, req.code, admin)}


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


class MorphologyRequest(BaseModel):
    text: str
    language: str = "auto"        # "auto" | "en" | "ta"
    tamil_engine: str = "stanza"  # "stanza" | "thamizhi"


@app.get("/api/health")
def health():
    espeak_ok, espeak_error = True, None
    try:
        ipa._get_backend("en")
    except Exception as e:
        espeak_ok, espeak_error = False, str(e)
    try:
        import thamizhi
        thamizhi_status = thamizhi.is_available()
    except Exception as e:
        thamizhi_status = {"ok": False, "reason": str(e)}
    try:
        ocr_status = ocr.is_available()
    except Exception as e:
        ocr_status = {"ok": False, "reason": str(e)}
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
    return {"models": transcription.model_status()}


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
        raise HTTPException(400, str(e))
    except Exception as e:
        # e.g. eSpeak NG missing — surface a readable message as JSON
        raise HTTPException(500, str(e))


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
        return morphology.analyze(text, req.language, req.tamil_engine)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        # e.g. model download failed, or Foma missing for ThamizhiMorph —
        # surface a readable message the UI can display.
        raise HTTPException(500, str(e))


# Plain `def` (not async) so FastAPI runs it in a threadpool — the server
# stays responsive while Whisper crunches the audio. The response is an
# NDJSON stream: one JSON object per line, emitted as transcription proceeds,
# so the client shows the transcript appearing live.
@app.post("/api/transcribe")
def transcribe(
    file: UploadFile = File(...),
    language: str = Form("auto"),
    model: str = Form("auto"),
    hotwords: str = Form(""),
):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            400,
            f"Unsupported file type '{ext}'. "
            f"Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    lang = None if language in ("auto", "", None) else language
    if lang is not None and lang not in ("en", "ta", "mix"):
        raise HTTPException(400, "language must be 'auto', 'en', 'ta' or 'mix'.")

    hot = hotwords.strip() or None
    if hot and len(hot) > 1000:
        raise HTTPException(400, "Key terms too long (max 1000 characters).")

    model_choice = None if model in ("auto", "", None) else model
    if model_choice is not None:
        problem = transcription.check_choice(model_choice, lang)
        if problem:
            raise HTTPException(400, problem)

    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
        size = 0
        while chunk := file.file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_UPLOAD_MB * 1024 * 1024:
                tmp.close()
                os.unlink(tmp.name)
                raise HTTPException(413, f"File exceeds {MAX_UPLOAD_MB} MB limit.")
            tmp.write(chunk)
        tmp_path = tmp.name

    def event_stream():
        # Emit a byte immediately so proxies (e.g. Cloudflare, which times out
        # an origin that stays silent for ~100s) see a fast response while the
        # model loads. The frontend ignores unknown event types.
        yield json.dumps({"type": "start"}) + "\n"
        try:
            for evt in transcription.transcribe_stream(
                tmp_path, language=lang, model=model_choice, hotwords=hot
            ):
                if evt["type"] == "done":
                    evt["filename"] = file.filename
                yield json.dumps(evt, ensure_ascii=False) + "\n"
        except Exception as e:  # surface as a stream event, not a dropped connection
            yield json.dumps({"type": "error", "message": str(e)}) + "\n"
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
DICTATION_MAX_MB = int(os.environ.get("DICTATION_MAX_MB", "25"))


@app.post("/api/dictate")
def dictate(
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
            tmp_path, language=lang, model=DICTATION_MODEL, hotwords=hot
        )
        return {
            "text": result.get("text", ""),
            "language": result.get("language"),
            "tanglish": result.get("tanglish", ""),
        }
    except Exception as e:
        raise HTTPException(500, str(e))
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
        raise HTTPException(500, str(e))
    caps["max_upload_mb"] = MAX_OCR_MB
    return caps


def _save_ocr_upload(file: UploadFile) -> tuple[str, str]:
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
    file: UploadFile = File(...),
    settings: str = Form("{}"),
):
    opts = _parse_settings(settings)
    tmp_path, _ext = _save_ocr_upload(file)
    filename = file.filename or "document"

    def event_stream():
        # Flush a byte straight away so proxies see a live response while a
        # first-use model download or a big render is still happening.
        yield json.dumps({"type": "start", "filename": filename}) + "\n"
        try:
            for evt in ocr.process_stream(tmp_path, filename, opts):
                yield json.dumps(evt, ensure_ascii=False) + "\n"
        except Exception as e:
            yield json.dumps({"type": "error", "message": str(e)}) + "\n"
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


@app.post("/api/ocr/pdf")
def ocr_searchable_pdf(
    file: UploadFile = File(...),
    settings: str = Form("{}"),
):
    """Same document back, with an invisible, selectable text layer added."""
    opts = _parse_settings(settings)
    tmp_path, _ext = _save_ocr_upload(file)
    filename = file.filename or "document"
    stem = Path(filename).stem or "document"
    try:
        data = ocr.searchable_pdf(tmp_path, filename, opts)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(501, str(e))
    except Exception as e:
        raise HTTPException(500, f"{type(e).__name__}: {e}")
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{stem}-searchable.pdf"'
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
