"""
Speech Elf — accounts asked for on the public website.

Someone can choose a password and link an authenticator app on the website. Their
browser hashes the password, then encrypts everything with a public key, so the
website only ever holds sealed requests. This computer fetches them, opens them
with the private key in website.key and lists them on the People page. Nothing
connects in: this module only makes outgoing requests.

Off unless website.key exists. To set it up:
    python backend/website.py setup https://example.org
and put the two public keys it prints in the website.

A website request can only ever become a NEW account. It can't reset a login,
approve others or change anything about an existing person.
"""

import base64
import json
import os
import re
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from urllib.parse import urlsplit

import auth

KEY_FILE = auth.ROOT / "website.key"
CHECK_SECONDS = 5 * 60
MAX_REPLY = 200_000
INFO = b"speech-elf-signup-v1"

ID_RE = re.compile(r"[0-9a-f]{32}")
EMAIL_RE = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")

_lock = threading.Lock()   # one check at a time
_taken_in: set[str] = set()  # already dealt with; the website may list them a little longer


class WebsiteError(Exception):
    """Shown to the approver on the People page."""


def enabled() -> bool:
    # run-offline.bat promises not to contact the internet.
    # This comes first: under its own Windows account the app may not even look for the key.
    return not os.environ.get("HF_HUB_OFFLINE") and KEY_FILE.exists() and auth.requests_open()


# ---------- keys ----------

def _load_keys():
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    saved = json.loads(KEY_FILE.read_text(encoding="utf-8"))
    return saved["site"], *(load_pem_private_key(saved[k].encode(), None) for k in ("open", "sign"))


def _public(key) -> str:
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    how = ((Encoding.X962, PublicFormat.UncompressedPoint)
           if isinstance(key, ec.EllipticCurvePrivateKey) else (Encoding.Raw, PublicFormat.Raw))
    return base64.b64encode(key.public_key().public_bytes(*how)).decode()


# ---------- opening a request ----------

def _open(key, sealed: dict) -> dict:
    """Decrypt what the browser sealed: ECDH on P-256, HKDF-SHA256, AES-256-GCM."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    k, iv, data = (base64.b64decode(sealed[n], validate=True) for n in ("k", "iv", "data"))
    if len(iv) != 12:
        raise ValueError("bad iv")
    shared = key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), k))
    info = INFO + k + base64.b64decode(_public(key))
    aes = HKDF(hashes.SHA256(), 32, b"", info).derive(shared)
    return json.loads(AESGCM(aes).decrypt(iv, data, INFO))


def _check(asked: dict) -> dict:
    """Accept only exactly what the sign-up page makes. Anyone can encrypt to the
    public key, so nothing in here is trusted."""
    def text(name: str, pattern) -> str:
        value = asked[name]
        if not isinstance(value, str) or not re.fullmatch(pattern, value):
            raise ValueError(f"bad {name}")
        return value

    name = " ".join(text("name", r"(?s).{1,80}").split())
    # No invisible or direction-changing characters. The two joiners are normal
    # in Tamil and other Indian scripts.
    if not name or any(unicodedata.category(c)[0] == "C" and c not in "\u200c\u200d" for c in name):
        raise ValueError("bad name")
    email = text("email", EMAIL_RE)
    if len(email) > 120:
        raise ValueError("bad email")
    if asked["iterations"] != auth.PBKDF2_ITERATIONS:
        raise ValueError("bad iterations")
    return {
        "username": text("username", auth.NEW_NAME_RE),
        "name": name,
        "email": email,
        "login": {
            "hash": text("hash", r"[0-9a-f]{64}"),
            "salt": text("salt", r"[0-9a-f]{32}"),
            "iterations": auth.PBKDF2_ITERATIONS,
            "totp": text("totp", r"[A-Z2-7]{32}"),
        },
    }


# ---------- talking to the website ----------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _ask(site: str, sign_key, body: dict) -> dict:
    raw = json.dumps({**body, "time": int(time.time())}).encode()
    signed = urlsplit(site).netloc.encode() + b"\n" + raw
    req = urllib.request.Request(site + "/signup/collect", data=raw, headers={
        "Content-Type": "application/json", "User-Agent": "SpeechElf",
        "X-Signature": base64.b64encode(sign_key.sign(signed)).decode()})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=15) as res:
            reply = json.loads(res.read(MAX_REPLY))
        if not isinstance(reply, dict):
            raise ValueError
        return reply
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise WebsiteError("The website refused this computer. Check that this computer's "
                               "clock is right and that the website has its current keys.")
        raise WebsiteError(f"The website could not hand over requests (error {e.code}).")
    except (OSError, ValueError):
        raise WebsiteError("The website could not be reached.")


def collect() -> int:
    """Fetch waiting requests. Returns how many were new."""
    if not enabled():
        return 0
    with _lock:
        try:
            site, open_key, sign_key = _load_keys()
        except Exception:  # damaged file, or the cryptography package is missing
            raise WebsiteError("website.key could not be used. Start Speech Elf with run.bat, "
                               "or set the website up again.")
        items = _ask(site, sign_key, {"list": True}).get("requests")
        done, new = [], 0
        for item in items if isinstance(items, list) else []:
            key = item.get("id") if isinstance(item, dict) else None
            if not isinstance(key, str) or not ID_RE.fullmatch(key):
                continue
            if key not in _taken_in:
                try:
                    asked = _check(_open(open_key, item["sealed"]))
                except Exception:
                    auth._log("WEB INVALID", "-", "website")
                else:
                    if not auth.add_web_request(key, asked):
                        continue  # list is full: leave it on the website for now
                    new += 1
                _taken_in.add(key)
            done.append(key)
        if done:  # only once they are safely stored here
            _ask(site, sign_key, {"delete": done})
        return new


def start() -> None:
    """Check every few minutes for as long as Speech Elf runs."""
    if not enabled():
        return

    def loop():
        while True:
            try:
                collect()
            except Exception:
                pass  # offline, for example; the People page says so when opened
            time.sleep(CHECK_SECONDS)

    threading.Thread(target=loop, daemon=True).start()


# ---------- command line ----------

def _setup(site: str) -> int:
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519
    from cryptography.hazmat.primitives.serialization import (
        Encoding, NoEncryption, PrivateFormat)
    site = site.rstrip("/")
    if not re.fullmatch(r"https://[a-z0-9.-]+", site):
        print("Give the website's address, for example https://example.org")
        return 1
    if not KEY_FILE.exists():
        pem = lambda k: k.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()
        auth._save(KEY_FILE, {"site": site,
                              "open": pem(ec.generate_private_key(ec.SECP256R1())),
                              "sign": pem(ed25519.Ed25519PrivateKey.generate())})
        print("Made website.key. Keep it on this computer only.")
    site, open_key, sign_key = _load_keys()
    print(f"\nPublic keys for {site} (safe to share):")
    print(f"  SEAL_KEY   = {_public(open_key)}\n  VERIFY_KEY = {_public(sign_key)}")
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["setup"] and len(sys.argv) == 3:
        sys.exit(_setup(sys.argv[2]))
    print(__doc__)
    sys.exit(1)
