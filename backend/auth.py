"""
Speech Elf — user accounts, two-step login and sessions.

Only people listed in users.json can sign in. Each has a password (stored
hashed) and an authenticator-app code (TOTP). Anyone may ask for an account or
a reset; the request waits in requests.json until the approver accepts it.
With no usable account, nobody gets in: the app never falls open.

Manage users on this computer:
    python backend/auth.py add meera      # new person, or reset their login
    python backend/auth.py remove meera
    python backend/auth.py list
    python backend/auth.py setup          # run.bat calls this at every start

Sessions are random IDs held in this server's memory, so signing out, removing
a user, resetting a login or restarting the server really ends them.
"""

import base64
import getpass
import hashlib
import hmac
import ipaddress
import json
import logging
import logging.handlers
import os
import re
import secrets
import struct
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
# Everything the running app writes. When it runs under its own Windows account
# (windows\isolate.ps1) this is a separate folder, the only one it may change.
DATA = Path(os.environ.get("SPEECH_ELF_DATA") or ROOT)
USERS_FILE = DATA / "users.json"
REQUESTS_FILE = DATA / "requests.json"
DEVICE_KEY_FILE = DATA / "device.key"
PUBLIC_FILE = DATA / "public.on"      # see main.py: visitors from the open internet
CLOSED_FILE = DATA / "requests.off"   # no new account requests for now
CONFIG_FILE = ROOT / "config.env"
LOG_FILE = DATA / "logs" / "login.log"

PBKDF2_ITERATIONS = 600_000
MIN_PASSWORD = 12
MAX_PASSWORD = 128
USERNAME_RE = re.compile(r"[\w.@-]{1,64}")

SESSION_COOKIE = "se_session"
SESSION_HOURS = 12          # signed out this long after signing in
SESSION_IDLE_MINUTES = 60   # or after this long without use


# ---------- user store ----------

def read_users() -> dict:
    """All accounts. Raises if users.json is damaged, so that the command line
    never overwrites accounts it could not read."""
    if not USERS_FILE.exists():
        return {}
    users = json.loads(USERS_FILE.read_text(encoding="utf-8"))["users"]
    if not isinstance(users, dict):
        raise ValueError("users.json is damaged")
    return users


def load_users() -> dict:
    """For the server: a damaged file means no accounts, so nobody gets in."""
    try:
        return read_users()
    except Exception:
        return {}


def _save(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def save_users(users: dict) -> None:
    _save(USERS_FILE, {"users": users})
    back_up_users()


# users.json also holds the only copy of everyone's locked data keys. Without it
# nobody can open what they saved, not even with a recovery key.
BACKUPS = DATA / "backups"
KEEP_BACKUPS = 30  # one file for each day on which something changed or the app started
_backup_problem = ""


def back_up_users() -> None:
    """The latest accounts of each day, here and in BACKUP_DIR if one is set. A
    problem never stops the app: it is shown on the People page."""
    global _backup_problem
    _backup_problem = ""
    try:
        if not read_users():
            return  # never put nothing in the place of a good copy
        now = USERS_FILE.read_bytes()
    except Exception:
        _backup_problem = "The accounts file can't be read, so it wasn't backed up."
        return
    second = os.environ.get("BACKUP_DIR", "").strip().strip('"')
    for folder in [BACKUPS] + ([Path(second)] if second else []):
        try:
            if folder == BACKUPS:
                folder.mkdir(exist_ok=True)
            tmp = folder / "users.json.tmp"
            tmp.write_bytes(now)
            os.replace(tmp, folder / f"users-{time.strftime('%Y-%m-%d')}.json")
            for old in sorted(folder.glob("users-????-??-??.json"))[:-KEEP_BACKUPS]:
                old.unlink()
        except OSError:
            _backup_problem = ("The accounts file could not be backed up to the second folder. "
                               "Is the drive connected?" if folder != BACKUPS else
                               "The accounts file could not be backed up. Is the disk full?")


def backup_status() -> dict:
    days = [p.stem[6:] for p in BACKUPS.glob("users-????-??-??.json")]
    return {"last": max(days, default=""), "problem": _backup_problem,
            "second": bool(os.environ.get("BACKUP_DIR", "").strip())}


_store_lock = threading.RLock()  # one change to users.json / requests.json at a time


def _hash_password(password: str, salt: bytes, iterations: int) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return dk.hex()


def password_problem(username: str, password: str) -> str | None:
    if len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters. A few random words work well."
    if len(password) > MAX_PASSWORD:
        return f"Use at most {MAX_PASSWORD} characters."
    low = re.sub(r"[\W_]", "", password.lower())
    for word in (username.lower(), "speechelf", "speechlab", "password", "qwerty",
                 "letmein", "welcome", "admin", "123456789", "abcdef"):
        low = low.replace(re.sub(r"[\W_]", "", word) or "\0", "")
    if len(set(low)) < 5:
        return "That password is too easy to guess."
    return None


def new_login(password: str, totp_secret: str) -> dict:
    salt = secrets.token_bytes(16)
    return {
        "hash": _hash_password(password, salt, PBKDF2_ITERATIONS),
        "salt": salt.hex(),
        "iterations": PBKDF2_ITERATIONS,
        "totp": totp_secret,
    }


def set_login(username: str, new: dict) -> None:
    """Add a person or replace their login. A reset keeps what else we know of
    them: whether they approve others, and their locked data key."""
    with _store_lock:
        users = read_users()
        users[username] = {**users.get(username, {}), **new}
        save_users(users)


def is_admin(username: str) -> bool:
    return bool(load_users().get(username, {}).get("admin"))


def set_vault(username: str, vault: dict) -> None:
    with _store_lock:
        users = read_users()
        if username not in users:
            raise LoginError(401, "Not logged in.")
        users[username]["vault"] = vault
        save_users(users)


def remove_user(username: str) -> bool:
    with _store_lock:
        users = read_users()
        if username not in users:
            return False
        del users[username]
        save_users(users)
    return True


# ---------- authenticator codes (TOTP, RFC 6238: SHA-1, 6 digits, 30 s) ----------

def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def totp_code(secret: str, step: int) -> str:
    mac = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    at = mac[-1] & 0x0F
    number = struct.unpack(">I", mac[at:at + 4])[0] & 0x7FFFFFFF
    return f"{number % 1_000_000:06d}"


def matching_step(secret: str, code: str) -> int | None:
    """The time step this code belongs to, allowing 30 s of clock drift."""
    now = int(time.time()) // 30
    found = None
    for step in (now - 1, now, now + 1):
        if hmac.compare_digest(totp_code(secret, step).encode(), code.encode()):
            found = step
    return found


def totp_uri(username: str, secret: str) -> str:
    return (f"otpauth://totp/{quote('Speech Elf:' + username)}"
            f"?secret={secret}&issuer=Speech%20Elf")


def qr_rows(text: str) -> list[str]:
    """A QR code as rows of 0 (light) and 1 (dark), with a light border. Empty if
    OpenCV is missing; people can then type the key instead."""
    try:
        import cv2
        img = cv2.QRCodeEncoder.create().encode(text).tolist()
    except Exception:
        return []
    edge = ["0" * (len(img[0]) + 4)] * 2
    return edge + ["00" + "".join("1" if v < 128 else "0" for v in row) + "00"
                   for row in img] + edge


# ---------- throttling ----------

class Throttle:
    """Slows down guessing. After `free` failures in a row the wait is 1 minute
    and doubles each time, up to 15 minutes. Forgotten after a quiet day."""

    MAX_KEYS = 10_000

    def __init__(self, free: int):
        self.free = free
        self._fails: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def begin(self, key: str) -> int:
        """Count an attempt as failed up front (so parallel guesses can't slip
        through). Returns seconds to wait; 0 means go ahead."""
        now = time.time()
        with self._lock:
            count, last = self._fails.get(key, (0, 0.0))
            if now - last > 86400:
                count = 0
            if count >= self.free:
                wait = last + min(900, 60 * 2 ** min(count - self.free, 10)) - now
                if wait > 0:
                    return int(wait) + 1
            self._fails.pop(key, None)
            while len(self._fails) >= self.MAX_KEYS:
                self._fails.pop(next(iter(self._fails)))  # oldest
            self._fails[key] = (count + 1, now)
            return 0

    def undo(self, key: str) -> None:
        """This attempt was fine after all. Earlier failures still count."""
        with self._lock:
            count, last = self._fails.get(key, (0, 0.0))
            if count > 1:
                self._fails[key] = (count - 1, last)
            else:
                self._fails.pop(key, None)

    def success(self, key: str) -> None:
        with self._lock:
            self._fails.pop(key, None)


class Lane:
    """Hashing a password is slow on purpose, so a crowd of strangers could keep
    the whole app waiting. Each lane runs a few at a time and turns the rest away
    at once. People on a device they have used before have a lane of their own."""

    def __init__(self, running: int, waiting: int):
        self._run = threading.BoundedSemaphore(running)
        self._room = threading.BoundedSemaphore(running + waiting)

    def __enter__(self):
        if not self._room.acquire(blocking=False):
            raise LoginError(503, "The server is busy. Try again in a moment.", 5)
        if not self._run.acquire(timeout=5):
            self._room.release()
            raise LoginError(503, "The server is busy. Try again in a moment.", 5)

    def __exit__(self, *_):
        self._run.release()
        self._room.release()


_by_account = Throttle(free=5)   # only names that exist, so strangers can't flush it
_by_unknown = Throttle(free=5)
_by_address = Throttle(free=20)
_strangers = Lane(running=2, waiting=6)
_known = Lane(running=2, waiting=6)
_asking = Lane(running=1, waiting=3)
_used_steps: dict[str, int] = {}
_used_lock = threading.Lock()


def _address_group(address: str) -> str:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if ip.version == 6:  # one connection usually owns a whole /64
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


# ---------- login ----------

class LoginError(Exception):
    def __init__(self, status: int, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.status, self.message, self.retry_after = status, message, retry_after


# A browser that has signed in before keeps a signed note saying so. Wrong tries
# from it are counted apart, so a stranger who keeps guessing at someone's name
# can't lock that person out of the devices they normally use. The note is not a
# login: password and code are still needed.

DEVICE_COOKIE = "se_device"
DEVICE_DAYS = 90
_device_key: bytes | None = None


def _device_mac(username: str, rec: dict, made: str, nonce: str) -> str:
    global _device_key
    if _device_key is None:
        try:
            key = DEVICE_KEY_FILE.read_bytes()
        except OSError:
            key = b""
        if len(key) != 32:
            key = secrets.token_bytes(32)
            try:
                DEVICE_KEY_FILE.write_bytes(key)
            except OSError:
                pass  # then notes last until the next start
        _device_key = key
    text = "|".join((username, _fingerprint(rec), made, nonce))
    return hmac.new(_device_key, text.encode(), hashlib.sha256).hexdigest()


def new_device(username: str) -> str:
    rec = load_users().get(username)
    made, nonce = str(int(time.time())), secrets.token_hex(16)
    return f"{made}.{nonce}.{_device_mac(username, rec, made, nonce)}" if rec else ""


def _is_known(device: str, username: str, rec: dict) -> bool:
    made, _, rest = device.partition(".")
    nonce, _, mac = rest.partition(".")
    if not (made.isascii() and made.isdigit() and len(made) < 12
            and time.time() - int(made) < DEVICE_DAYS * 86400):
        return False
    return hmac.compare_digest(mac.encode(), _device_mac(username, rec, made, nonce).encode())


def login(username: str, password: str, code: str, address: str, remote: bool,
          device: str = "") -> tuple[str, str]:
    """Check both steps. Returns (username, new session ID) or raises LoginError."""
    users = load_users()
    if username not in users and username.lower() in users:
        username = username.lower()
    rec = users.get(username)
    # Unknown names are not logged: people sometimes type a password there.
    who = username if rec else "(unknown user)"
    known = bool(rec and device) and _is_known(device, username, rec)

    # Guesses from outside never lock out someone sitting at this computer or
    # using a device they signed in on before, so those are counted separately.
    by_name = _by_account if rec else _by_unknown
    where = f"device {device.split('.')[1]}" if known else "remote" if remote else "local"
    account_key = f"{where}:{username}"
    address_key = _address_group(address)
    # The address comes first: once it is blocked, its tries can't lock accounts.
    wait = _by_address.begin(address_key) if remote and not known else 0
    if not wait:
        wait = by_name.begin(account_key)
    if wait:
        _log_blocked(who, address)
        minutes = (wait + 59) // 60
        raise LoginError(429, f"Too many attempts. Try again in {minutes} min.", wait)

    try:
        with _known if known or not remote else _strangers:
            # Same work for unknown names, so timing doesn't reveal who has an account.
            salt = bytes.fromhex(rec["salt"]) if rec else b"\0" * 16
            rounds = int(rec["iterations"]) if rec else PBKDF2_ITERATIONS
            got = _hash_password(password, salt, rounds)
    except LoginError:  # too busy to look, so it doesn't count as a wrong try
        by_name.undo(account_key)
        if remote and not known:
            _by_address.undo(address_key)
        raise
    password_ok = hmac.compare_digest(got, rec["hash"] if rec else "0" * 64) and bool(rec)

    if password_ok and not rec.get("totp"):
        _log("NEEDS SETUP", who, address)
        if not remote:  # an outsider isn't told that the password was right
            raise LoginError(403, "This account needs an authenticator app. "
                                  "Restart Speech Elf on its own computer to set it up.")

    ok = False
    if password_ok and rec.get("totp"):
        step = matching_step(rec["totp"], re.sub(r"\s", "", code))
        if step is not None:
            with _used_lock:  # each code works once
                # Per authenticator, so a new phone starts fresh after a reset.
                phone = hashlib.sha256(f"{username}|{rec['totp']}".encode()).hexdigest()
                if step > _used_steps.get(phone, 0):
                    _used_steps[phone] = step
                    ok = True
    if not ok:
        _log("FAILED", who, address)
        raise LoginError(401, "Wrong username, password or code. "
                              "If you just used this code, wait for the next one. "
                              "New accounts and resets work once they are approved.")

    by_name.success(account_key)
    if remote and not known:
        # Only this try. Otherwise someone with an account could clear their
        # address between guesses at other people's.
        _by_address.undo(address_key)
    before = last_sign_in(username)
    _log("OK", who, address)
    return username, _create_session(username, rec, before)


# ---------- sessions ----------

_sessions: dict[str, dict] = {}  # sha256(session ID) → details
_sessions_lock = threading.Lock()


def _key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _fingerprint(rec: dict) -> str:
    """Changes when the login is reset, which ends that person's sessions."""
    return hashlib.sha256(f"{rec['hash']}|{rec.get('totp')}".encode()).hexdigest()


def _expired(s: dict, now: float) -> bool:
    return (now - s["created"] > SESSION_HOURS * 3600
            or now - s["seen"] > SESSION_IDLE_MINUTES * 60)


def _create_session(username: str, rec: dict, before: dict | None = None) -> str:
    token = secrets.token_urlsafe(32)
    now = time.time()
    with _sessions_lock:
        for k in [k for k, s in _sessions.items() if _expired(s, now)]:
            del _sessions[k]
        _sessions[_key(token)] = {
            "user": username, "created": now, "seen": now, "fp": _fingerprint(rec),
            "before": before,
        }
    return token


def verify_session(token: str) -> str | None:
    """The username if this session is valid (and mark it as used), else None."""
    if not token:
        return None
    key, now = _key(token), time.time()
    with _sessions_lock:
        s = _sessions.get(key)
        if not s:
            return None
        rec = load_users().get(s["user"])
        if _expired(s, now) or not rec or _fingerprint(rec) != s["fp"]:
            del _sessions[key]
            return None
        s["seen"] = now
        return s["user"]


def touch_session(token: str) -> None:
    """Keep a session alive while a long transcription is still streaming."""
    with _sessions_lock:
        s, now = _sessions.get(_key(token)), time.time()
        if s and not _expired(s, now):  # never bring an ended session back
            s["seen"] = now


def session_before(token: str) -> dict | None:
    """This person's previous sign-in, as it was when this session began."""
    with _sessions_lock:
        s = _sessions.get(_key(token))
        return s and s["before"]


def end_all_sessions(admin: str) -> int:
    with _sessions_lock:
        count = len(_sessions)
        _sessions.clear()
    _log("ALL OUT", admin, "-")
    return count


def end_session(token: str) -> None:
    with _sessions_lock:
        s = _sessions.pop(_key(token), None)
    if s:
        _log("SIGNED OUT", s["user"], "-")


# ---------- asking for an account or a reset ----------
#
# Both are the same request: a new password and authenticator for a username. It
# changes nothing until the approver accepts it, and for that they must type the
# approval code, which only the person who made the request has been shown. So
# nobody can take over a name by asking first and hoping for a quick click.
#
# Requests from the public website (see website.py) have no such code. They carry
# a name and email address for the approver to recognise, and can only become a
# new account: approving one never touches an existing login.

REQUEST_DAYS = 7
MAX_REQUESTS = 20
MAX_PER_ADDRESS = 3          # waiting at once, so one visitor can't fill the list
MAX_WEB_REQUESTS = 30        # counted apart, so neither can crowd out the other
DRAFT_SECONDS = 15 * 60
NEW_NAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{1,31}")
CODE_LETTERS = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"

_by_request = Throttle(free=10)
_drafts: dict[str, dict] = {}  # waiting for the first authenticator code


def _tidy(code: str) -> str:
    return re.sub(r"[\W_]", "", code).upper()


def load_requests() -> dict:
    try:
        saved = json.loads(REQUESTS_FILE.read_text(encoding="utf-8"))["requests"]
    except (OSError, ValueError, KeyError):
        return {}
    limit = time.time() - REQUEST_DAYS * 86400
    return {k: r for k, r in saved.items() if r["created"] > limit}


def _asked_here(waiting: dict) -> int:
    return sum(1 for r in waiting.values() if r.get("source") != "web")


def _find_name(username: str, users: dict) -> str | None:
    """Names differing only in capitals are the same person, never a new one."""
    return next((u for u in users if u.lower() == username.lower()), None)


def _full() -> LoginError:
    return LoginError(503, "Too many requests are waiting. Ask the person who runs "
                           "Speech Elf to go through them, then try again.")


def requests_open() -> bool:
    return not CLOSED_FILE.exists()


def set_requests_open(is_open: bool, admin: str) -> None:
    if is_open:
        CLOSED_FILE.unlink(missing_ok=True)
    else:
        CLOSED_FILE.touch()
    _log("REQS OPEN" if is_open else "REQS CLOSED", admin, "-")


def _check_room(address: str, waiting: dict) -> None:
    if not requests_open():
        raise LoginError(403, "New accounts and resets are closed for now. Ask the person "
                              "who runs Speech Elf.")
    here = sum(1 for r in waiting.values() if r.get("source") != "web"
               and _address_group(r["address"]) == _address_group(address))
    if _asked_here(waiting) >= MAX_REQUESTS or here >= MAX_PER_ADDRESS:
        raise _full()


def start_request(username: str, password: str, address: str) -> dict:
    """Step 1: choose a name and password; get a key for the authenticator app."""
    _check_room(address, load_requests())
    username = username.lower()
    if not NEW_NAME_RE.fullmatch(username):
        raise LoginError(400, "Usernames are 2 to 32 characters: a-z, 0-9 and . _ - only.")
    problem = password_problem(username, password)
    if problem:
        raise LoginError(400, problem)
    wait = _by_request.begin(_address_group(address))
    if wait:
        raise LoginError(429, f"Too many requests. Try again in {(wait + 59) // 60} min.", wait)

    secret = new_totp_secret()
    with _asking:
        new = new_login(password, secret)
    now, draft_id = time.time(), secrets.token_urlsafe(24)
    name = _find_name(username, load_users()) or username
    with _store_lock:
        for k in [k for k, d in _drafts.items() if now - d["created"] > DRAFT_SECONDS]:
            del _drafts[k]
        while len(_drafts) >= 100:
            _drafts.pop(next(iter(_drafts)))  # oldest
        _drafts[draft_id] = {"username": name, "login": new, "created": now,
                             "address": address, "tries": 0}
    return {"id": draft_id, "username": username, "key": secret,
            "qr": qr_rows(totp_uri(username, secret))}


def _checked_draft(draft_id: str, code: str) -> dict:
    """The waiting account whose authenticator gave this code. Call with _store_lock held."""
    d = _drafts.get(draft_id)
    if not d or time.time() - d["created"] > DRAFT_SECONDS or d["tries"] >= 20:
        _drafts.pop(draft_id, None)
        raise LoginError(410, "This took too long. Please start again.")
    d["tries"] += 1
    if matching_step(d["login"]["totp"], re.sub(r"\s", "", code)) is None:
        raise LoginError(400, "That code did not match. Check that the phone's clock "
                              "is set automatically, then try the next code.")
    return d


def anyone_can_sign_in() -> bool:
    return any(rec.get("totp") for rec in read_users().values())


def confirm_first(draft_id: str, code: str, reset: bool = False) -> None:
    """The first account needs no approval, and approves the ones after it. With reset,
    someone who is here already gets a new password and phone, and keeps the rest."""
    with _store_lock:
        d = _checked_draft(draft_id, code)
        if reset and d["username"] not in read_users():
            raise LoginError(404, "There is no account with this name here.")
        if not reset and anyone_can_sign_in():
            raise LoginError(409, "There is an account already. Sign in, or ask for one.")
        del _drafts[draft_id]
        set_login(d["username"], d["login"])
        if not reset:
            users = read_users()
            users[d["username"]]["admin"] = True
            save_users(users)
    _log("LOGIN RESET FROM THE WINDOW" if reset else "FIRST LOGIN", d["username"], d["address"])


def confirm_request(draft_id: str, code: str) -> str:
    """Step 2: prove the authenticator works. Returns the approval code."""
    with _store_lock:
        d = _checked_draft(draft_id, code)
        waiting = load_requests()
        _check_room(d["address"], waiting)
        del _drafts[draft_id]
        approval = "".join(secrets.choice(CODE_LETTERS) for _ in range(8))
        waiting[secrets.token_hex(8)] = {
            "username": d["username"], "login": d["login"], "created": time.time(),
            "address": d["address"], "code": hashlib.sha256(approval.encode()).hexdigest(),
        }
        _save(REQUESTS_FILE, {"requests": waiting})
    _log("REQUESTED", d["username"], d["address"])
    return f"{approval[:4]}-{approval[4:]}"


def add_web_request(request_id: str, asked: dict) -> bool:
    """Keep a checked request from the website. False if too many are waiting."""
    with _store_lock:
        waiting = load_requests()
        if request_id not in waiting:
            if len(waiting) - _asked_here(waiting) >= MAX_WEB_REQUESTS:
                return False
            waiting[request_id] = {
                "username": asked["username"], "login": asked["login"], "created": time.time(),
                "address": "website", "code": "", "source": "web",
                "name": asked["name"], "email": asked["email"],
            }
            _save(REQUESTS_FILE, {"requests": waiting})
            _log("REQUESTED", asked["username"], "website")
    return True


def decide_request(request_id: str, approve: bool, code: str, admin: str) -> str:
    with _store_lock:
        waiting = load_requests()
        r = waiting.get(request_id)
        if not r:
            raise LoginError(404, "That request is no longer waiting.")
        name = r["username"]
        web = r.get("source") == "web"
        if approve:
            if web:
                if _find_name(name, read_users()):
                    raise LoginError(409, f"The username '{name}' is already in use. Refuse this "
                                          "request and ask them to choose another one.")
                set_login(name, {**r["login"], "name": r["name"], "email": r["email"]})
            else:
                typed = hashlib.sha256(_tidy(code).encode()).hexdigest()
                if not hmac.compare_digest(typed, r["code"]):
                    raise LoginError(400, "That is not this request's code. Check with the "
                                          "person themselves before you approve.")
                set_login(name, r["login"])  # also ends their old sessions
            for where in ("remote", "local"):
                _by_account.success(f"{where}:{name}")
            waiting = {k: x for k, x in waiting.items() if x["username"] != name}
        else:
            del waiting[request_id]
        _save(REQUESTS_FILE, {"requests": waiting})
    _log("APPROVED" if approve else "REFUSED", name, f"by:{admin}")
    return name


def people() -> dict:
    users = load_users()
    waiting = load_requests()

    def about(k: str, r: dict) -> dict:
        out = {"id": k, "username": r["username"], "reset": r["username"] in users,
               "created": r["created"], "address": r["address"]}
        if r.get("source") == "web":
            # Two requests for one person: one of them may not be theirs.
            twice = any(j != k and x.get("source") == "web"
                        and (x["email"].lower() == r["email"].lower()
                             or x["username"] == r["username"]) for j, x in waiting.items())
            out |= {"web": True, "name": r["name"], "email": r["email"], "twice": twice,
                    "taken": bool(_find_name(r["username"], users))}
        return out

    return {
        "waiting": [about(k, r) for k, r in
                    sorted(waiting.items(), key=lambda kv: kv[1]["created"])],
        "users": [
            {"username": u, "admin": bool(rec.get("admin")), "ready": bool(rec.get("totp")),
             "name": rec.get("name", ""), "email": rec.get("email", "")}
            for u, rec in sorted(users.items())
        ],
    }


# ---------- login log ----------

_logger = logging.getLogger("speechelf.login")
_logger.propagate = False


def _log(event: str, who: str, address: str) -> None:
    """Who signed in, when, from where. Never passwords, codes or file names."""
    try:
        if not any(isinstance(h, logging.handlers.RotatingFileHandler) for h in _logger.handlers):
            LOG_FILE.parent.mkdir(exist_ok=True)
            handler = logging.handlers.RotatingFileHandler(
                LOG_FILE, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s  %(message)s"))
            _logger.addHandler(handler)
            _logger.setLevel(logging.INFO)
        _logger.info("%-11s  %s  %s", event, who, re.sub(r"[^\w.:-]", "?", address)[:64])
    except OSError:
        pass  # a full disk must not stop people signing in


_last_blocked: dict[str, float] = {}


def _log_blocked(who: str, address: str) -> None:
    """At most one line a minute each, so a flood can't push out the rest."""
    now, key = time.time(), f"{who}|{_address_group(address)}"
    if len(_last_blocked) > 5000:
        _last_blocked.clear()
    if now - _last_blocked.get(key, 0) > 60:
        _last_blocked[key] = now
        _log("BLOCKED", who, address)


_LOG_LINE = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+  (.{11})  (.+)  (\S+)")


def _events():
    """The login log, oldest first: (local time as text, event, who, address)."""
    for n in range(5, -1, -1):
        try:
            lines = Path(f"{LOG_FILE}.{n}" if n else LOG_FILE).read_text(
                encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            m = _LOG_LINE.fullmatch(line)
            if m:
                yield m[1], m[2].strip(), m[3], m[4]


def _seconds(when: str) -> float:
    return time.mktime(time.strptime(when, "%Y-%m-%d %H:%M:%S"))


def _days_ago(days: int) -> str:  # these texts sort by time
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - days * 86400))


def last_sign_in(username: str) -> dict | None:
    """When and where they last signed in, and wrong tries on their name since."""
    last, failed = None, 0
    for when, event, who, address in _events():
        if who != username:
            continue
        if event == "OK":
            last, failed = {"time": _seconds(when), "address": address}, 0
        elif event in ("FAILED", "BLOCKED"):
            failed += 1
    return {**last, "failed": failed} if last else None


def warnings(days: int = 7) -> dict:
    """For the approver: what looked unusual lately. `now` counts the last day."""
    since, day = _days_ago(days), _days_ago(1)
    accounts: dict[str, dict] = {}
    unknown = {"tries": 0, "addresses": set()}
    new_places, seen, recent = [], {}, 0
    for when, event, who, address in _events():
        if event == "OK":
            places = seen.setdefault(who, set())
            place = _address_group(address)
            if places and place not in places and when > since:
                new_places.append({"who": who, "address": address, "time": _seconds(when)})
            places.add(place)
        elif event in ("FAILED", "BLOCKED") and when > since:
            recent += when > day
            if who == "(unknown user)":
                unknown["tries"] += 1
                unknown["addresses"].add(address)
            else:
                a = accounts.setdefault(who, {"tries": 0, "blocked": 0})
                a["tries" if event == "FAILED" else "blocked"] += 1
    return {
        "now": recent >= 10,
        "accounts": [{"who": w, **a} for w, a in sorted(accounts.items())
                     if a["tries"] >= 5 or a["blocked"]],
        "unknown": {"tries": unknown["tries"], "addresses": len(unknown["addresses"])},
        "new_places": new_places[-10:],
    }


# ---------- command line ----------

def _print_qr(rows: list[str]) -> bool:
    if not rows:
        return False
    rows = rows + ["0" * len(rows[0])] * (len(rows) % 2)
    try:
        os.system("")  # turns on colours in the Windows console
        for top, low in zip(rows[::2], rows[1::2]):
            print("\x1b[30;107m" + "".join(
                {"00": " ", "10": "▀", "01": "▄", "11": "█"}[a + b]
                for a, b in zip(top, low)) + "\x1b[0m")
        return True
    except UnicodeError:
        return False


def _enrol(username: str) -> bool:
    """Ask for a password and link an authenticator app. Saves only when both work."""
    print(f"\nSetting up the login for '{username}'.")
    while True:
        pw = getpass.getpass(f"New password (at least {MIN_PASSWORD} characters, "
                             "hidden as you type; Enter to cancel): ")
        if not pw:
            return False
        problem = password_problem(username, pw)
        if problem:
            print(problem)
        elif getpass.getpass("Same password again: ") != pw:
            print("Those did not match.")
        else:
            break

    secret = new_totp_secret()
    print("\nOn the phone, open an authenticator app (Google Authenticator, Microsoft\n"
          "Authenticator, ...), add an account and scan this:\n")
    if not _print_qr(qr_rows(totp_uri(username, secret))):
        print("(The QR code could not be drawn. Use the key below.)")
    print("\nOr type this key into the app: "
          + " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)))
    print("Treat the QR code and key like a password.\n")
    while True:
        code = re.sub(r"\s", "", input("6-digit code the app shows (Enter to cancel): "))
        if not code:
            return False
        if matching_step(secret, code) is not None:
            break
        print("That code did not match. Check that the phone's clock is set automatically.")
    set_login(username, new_login(pw, secret))
    print(f"Done. '{username}' can now sign in.")
    return True


def _drop_old_shared_login() -> None:
    """Offer to delete the plain-text login that older versions kept in config.env."""
    if not CONFIG_FILE.exists():
        return
    text = CONFIG_FILE.read_bytes().decode("utf-8")
    pattern = re.compile(r"^APP_(?:USERNAME|PASSWORD)=(.*?)\r?$\n?", re.M)
    if not any(v.strip() for v in pattern.findall(text)):
        return
    print("\nconfig.env still holds the old shared username and password in plain text.\n"
          "They no longer work. Anyone who used them can choose 'Create an account'\n"
          "on the sign-in page.")
    if input("Delete the old ones from config.env? [Y/n] ").strip().lower() in ("", "y", "yes"):
        CONFIG_FILE.write_bytes(pattern.sub("", text).encode("utf-8"))
        print("Deleted.")


def _choose_admin() -> None:
    """Someone has to approve new accounts and resets."""
    users = read_users()
    ready = sorted(u for u, rec in users.items() if rec.get("totp"))
    if not ready or any(rec.get("admin") and rec.get("totp") for rec in users.values()):
        return
    name = ready[0]
    while len(ready) > 1:
        name = input(f"Who approves new accounts and resets? ({', '.join(ready)}): ").strip()
        if name in ready:
            break
    users[name]["admin"] = True
    save_users(users)
    print(f"'{name}' approves new accounts and password resets, on the People page.")


def _setup() -> int:
    """Finish any account that can't sign in yet. Silent when all is in order."""
    users = read_users()
    todo = [u for u, rec in users.items() if not rec.get("totp")]
    if not users:
        name = input("No accounts yet. Choose a username: ").strip()
        if not USERNAME_RE.fullmatch(name):
            print("Use letters, numbers and . _ - @ only.")
            return 1
        todo = [name]
    elif todo:
        print("\nSpeech Elf now needs a new password and an authenticator app for each person.")
    for name in todo:
        if not _enrol(name):
            print(f"Skipped '{name}'. That account can't sign in until this is done.")
    _choose_admin()
    _drop_old_shared_login()
    if any(rec.get("totp") for rec in read_users().values()):
        return 0
    print("\nNo account can sign in yet, so Speech Elf was not started.")
    return 1


def _cli() -> int:
    args = sys.argv[1:]
    cmd = args[0] if args else ""
    if cmd == "setup":
        return _setup()
    if cmd == "list":
        for name, rec in sorted(read_users().items()):
            print(name + ("  (approves others)" if rec.get("admin") else "")
                  + ("" if rec.get("totp") else "  (not set up yet, can't sign in)"))
        return 0
    if cmd not in ("add", "remove") or len(args) != 2:
        print(__doc__)
        return 1
    name = args[1].strip()
    if cmd == "remove":
        done = remove_user(name)
        print(f"User '{name}' removed." if done else f"User '{name}' not found.")
        return 0 if done else 1
    if not USERNAME_RE.fullmatch(name):
        print("Use letters, numbers and . _ - @ only.")
        return 1
    return 0 if _enrol(name) else 1


if __name__ == "__main__":
    try:
        sys.exit(_cli())
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.")
        sys.exit(1)
