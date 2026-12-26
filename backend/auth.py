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
USERS_FILE = ROOT / "users.json"
REQUESTS_FILE = ROOT / "requests.json"
CONFIG_FILE = ROOT / "config.env"
LOG_FILE = ROOT / "logs" / "login.log"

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
        users[username]["vault"] = vault
        save_users(users)


def remove_user(username: str) -> bool:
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

    def success(self, key: str) -> None:
        with self._lock:
            self._fails.pop(key, None)


_by_account = Throttle(free=5)
_by_address = Throttle(free=20)
_hash_slots = threading.BoundedSemaphore(4)  # hashing is slow on purpose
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


def _hash_slot() -> threading.BoundedSemaphore:
    if not _hash_slots.acquire(timeout=5):
        raise LoginError(503, "The server is busy. Try again in a moment.", 5)
    return _hash_slots


def login(username: str, password: str, code: str, address: str, remote: bool) -> tuple[str, str]:
    """Check both steps. Returns (username, new session ID) or raises LoginError."""
    users = load_users()
    if username not in users and username.lower() in users:
        username = username.lower()
    rec = users.get(username)
    # Unknown names are not logged: people sometimes type a password there.
    who = username if rec else "(unknown user)"

    # Guesses through the public link never lock out someone sitting at this
    # computer, so the two are counted separately.
    account_key = f"{'remote' if remote else 'local'}:{username}"
    address_key = _address_group(address)
    wait = _by_account.begin(account_key)
    if not wait and remote:
        wait = _by_address.begin(address_key)
    if wait:
        _log("BLOCKED", who, address)
        minutes = (wait + 59) // 60
        raise LoginError(429, f"Too many attempts. Try again in {minutes} min.", wait)

    slot = _hash_slot()
    try:
        # Same work for unknown names, so timing doesn't reveal who has an account.
        salt = bytes.fromhex(rec["salt"]) if rec else b"\0" * 16
        rounds = int(rec["iterations"]) if rec else PBKDF2_ITERATIONS
        got = _hash_password(password, salt, rounds)
        password_ok = hmac.compare_digest(got, rec["hash"] if rec else "0" * 64) and bool(rec)
    finally:
        slot.release()

    if password_ok and not rec.get("totp"):
        _log("NEEDS SETUP", who, address)
        raise LoginError(403, "This account needs an authenticator app. "
                              "Restart Speech Elf on its own computer to set it up.")

    ok = False
    if password_ok:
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

    _by_account.success(account_key)
    if remote:
        _by_address.success(address_key)
    _log("OK", who, address)
    return username, _create_session(username, rec)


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


def _create_session(username: str, rec: dict) -> str:
    token = secrets.token_urlsafe(32)
    now = time.time()
    with _sessions_lock:
        for k in [k for k, s in _sessions.items() if _expired(s, now)]:
            del _sessions[k]
        _sessions[_key(token)] = {
            "user": username, "created": now, "seen": now, "fp": _fingerprint(rec),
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
        s = _sessions.get(_key(token))
        if s:
            s["seen"] = time.time()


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


def start_request(username: str, password: str, address: str) -> dict:
    """Step 1: choose a name and password; get a key for the authenticator app."""
    username = username.lower()
    if not NEW_NAME_RE.fullmatch(username):
        raise LoginError(400, "Usernames are 2 to 32 characters: a-z, 0-9 and . _ - only.")
    problem = password_problem(username, password)
    if problem:
        raise LoginError(400, problem)
    wait = _by_request.begin(_address_group(address))
    if wait:
        raise LoginError(429, f"Too many requests. Try again in {(wait + 59) // 60} min.", wait)
    if _asked_here(load_requests()) >= MAX_REQUESTS:
        raise _full()

    secret = new_totp_secret()
    slot = _hash_slot()
    try:
        new = new_login(password, secret)
    finally:
        slot.release()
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


def confirm_request(draft_id: str, code: str) -> str:
    """Step 2: prove the authenticator works. Returns the approval code."""
    with _store_lock:
        d = _drafts.get(draft_id)
        if not d or time.time() - d["created"] > DRAFT_SECONDS or d["tries"] >= 20:
            _drafts.pop(draft_id, None)
            raise LoginError(410, "This took too long. Please start again.")
        d["tries"] += 1
        if matching_step(d["login"]["totp"], re.sub(r"\s", "", code)) is None:
            raise LoginError(400, "That code did not match. Check that the phone's clock "
                                  "is set automatically, then try the next code.")
        waiting = load_requests()
        if _asked_here(waiting) >= MAX_REQUESTS:
            raise _full()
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
        if not _logger.handlers:
            LOG_FILE.parent.mkdir(exist_ok=True)
            handler = logging.handlers.RotatingFileHandler(
                LOG_FILE, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s  %(message)s"))
            _logger.addHandler(handler)
            _logger.setLevel(logging.INFO)
        _logger.info("%-11s  %s  %s", event, who, re.sub(r"[^\w.:-]", "?", address)[:64])
    except OSError:
        pass  # a full disk must not stop people signing in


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
