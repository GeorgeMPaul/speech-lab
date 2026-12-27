"""Attacks on Speech Elf, with made-up people. Run: python -m pytest tests"""

import io
import json
import os
import re
import shlex
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
os.environ["SPEECH_ELF_DATA"] = tempfile.mkdtemp()
os.environ["TEMP"] = os.environ["TMPDIR"] = tempfile.mkdtemp()
sys.path.insert(0, str(ROOT / "backend"))

from starlette.testclient import TestClient  # noqa: E402

import auth  # noqa: E402
import main  # noqa: E402
import media  # noqa: E402
import ocr  # noqa: E402

PASSWORD = "Correct-horse-battery-9"
OUTSIDE = ("203.0.113.9", 5000)


def person(name, admin=False):
    secret = auth.new_totp_secret()
    auth.set_login(name, {**auth.new_login(PASSWORD, secret), "admin": admin})
    return secret


def browser(address=("127.0.0.1", 5000), host="localhost"):
    return TestClient(main.app, base_url=f"http://{host}", client=address, follow_redirects=False)


def sign_in(c, name, secret, password=PASSWORD):
    auth._used_steps.clear()
    code = auth.totp_code(secret, int(time.time()) // 30)
    return c.post("/api/login", json={"username": name, "password": password, "code": code})


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(auth, "PBKDF2_ITERATIONS", 1000)
    for f in (auth.USERS_FILE, auth.REQUESTS_FILE, auth.PUBLIC_FILE, auth.CLOSED_FILE):
        f.unlink(missing_ok=True)
    if auth.LOG_FILE.exists():
        auth.LOG_FILE.write_text("")
    for t in (auth._by_account, auth._by_unknown, auth._by_address, auth._by_request):
        t._fails.clear()
    auth._sessions.clear()
    auth._drafts.clear()
    auth._last_blocked.clear()


def tone(seconds=1):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(8000)
        w.writeframes(b"\x00\x20" * 8000 * seconds)
    return out.getvalue()


# ---------- a stranger ----------

def test_stranger_reaches_only_the_sign_in_pages():
    c = browser(OUTSIDE)
    for route in main.app.routes:
        for method in getattr(route, "methods", None) or ["GET"]:
            path = getattr(route, "path", "")
            if path.startswith("/api/") and path not in main.PUBLIC_PATHS:
                assert c.request(method, path).status_code == 401, path
    for path in ("/", "/app.js", "/people.html", "/docs", "/openapi.json", "/../users.json"):
        assert c.get(path).status_code == 302, path


def test_public_access_is_off_until_turned_on():
    c = browser(OUTSIDE)
    for mark in ("Tailscale-Funnel-Request", "CF-Connecting-IP", "CF-Ray"):
        assert c.get("/login.html", headers={mark: "?1"}).status_code == 403
    auth.PUBLIC_FILE.touch()
    assert c.get("/login.html", headers={"Tailscale-Funnel-Request": "?1"}).status_code == 200


def test_made_up_address_does_not_beat_the_limit():
    auth.PUBLIC_FILE.touch()
    c = browser(OUTSIDE)
    seen = [c.post("/api/login", json={"username": f"n{i}", "password": "x" * 12, "code": "1"},
                   headers={"CF-Connecting-IP": f"198.51.100.{i}"}).status_code for i in range(24)]
    assert seen == [401] * 20 + [429] * 4


def test_own_account_does_not_reset_the_address_limit():
    secret = person("asha")
    c = browser(OUTSIDE)
    for i in range(19):
        c.post("/api/login", json={"username": f"n{i}", "password": "x" * 12, "code": "1"})
    assert sign_in(c, "asha", secret).status_code == 200
    c.cookies.clear()
    last = [c.post("/api/login", json={"username": f"m{i}", "password": "x" * 12, "code": "1"})
            .status_code for i in range(3)]
    assert last == [401, 429, 429]


def test_stranger_cannot_lock_someone_out_of_their_own_device():
    secret = person("asha")
    mine = browser(("198.51.100.7", 1))
    assert sign_in(mine, "asha", secret).status_code == 200
    mine.post("/api/logout")
    stranger = browser(OUTSIDE)
    for _ in range(8):
        last = sign_in(stranger, "asha", secret, "wrong-wrong-wrong")
    assert last.status_code == 429
    assert sign_in(browser(("198.51.100.8", 1)), "asha", secret).status_code == 429  # new device
    assert sign_in(mine, "asha", secret).status_code == 200


def test_device_note_is_not_a_login_and_cannot_be_forged():
    secret = person("asha")
    c = browser(OUTSIDE)
    sign_in(c, "asha", secret)
    note = c.cookies[auth.DEVICE_COOKIE]
    rec = auth.load_users()["asha"]
    assert auth._is_known(note, "asha", rec)
    person("bala")
    assert not auth._is_known(note, "bala", auth.load_users()["bala"])
    for bad in ("", ".", "..", "1.2.3", note[:-1] + "x", "9" * 400, "é.é.é"):
        assert not auth._is_known(bad, "asha", rec), bad
    other = browser(OUTSIDE)
    other.cookies.set(auth.DEVICE_COOKIE, note)
    assert other.get("/api/me").status_code == 401
    person("asha")  # a reset ends it
    assert not auth._is_known(note, "asha", auth.load_users()["asha"])


def test_requests_are_limited_per_visitor_and_can_be_closed():
    c = browser(OUTSIDE)

    def ask(who, name):
        r = who.post("/api/request", json={"username": name, "password": PASSWORD})
        if r.status_code != 200:
            return r.status_code
        code = auth.totp_code(r.json()["key"], int(time.time()) // 30)
        return who.post("/api/request/confirm", json={"id": r.json()["id"], "code": code}).status_code

    assert [ask(c, f"new{i}") for i in range(4)] == [200, 200, 200, 503]
    other = browser(("198.51.100.7", 1))
    assert ask(other, "newer") == 200
    auth.set_requests_open(False, "asha")
    assert ask(other, "newest") == 403


def test_strange_hosts_and_other_sites_are_refused():
    assert browser(host="evil.example").get("/login.html").status_code == 400
    assert browser(host="speechelf.xyz").get("/login.html").status_code == 400
    assert browser(host="pc.tail1234.ts.net").get("/login.html").status_code == 200
    c = browser()
    body = {"username": "a", "password": "x", "code": "1"}
    for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"},
                    {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
        assert c.post("/api/login", json=body, headers=headers).status_code == 403
    assert c.post("/api/login", json=body, headers={"Origin": "http://localhost"}).status_code == 401


def test_large_or_unmeasured_messages_are_refused_unread():
    c = browser()

    def endless():
        raise AssertionError("the body was read")
        yield b""

    assert c.post("/api/login", content=endless()).status_code == 411
    assert c.post("/api/login", content=b"x" * 5000).status_code == 413
    secret = person("asha")
    sign_in(c, "asha", secret)
    assert c.post("/api/transcribe", content=endless()).status_code == 411
    big = str((main.MAX_UPLOAD_MB + 2) * main.MB)
    assert c.post("/api/transcribe", content=b"", headers={"Content-Length": big}).status_code == 413
    assert c.post("/api/ipa", content=b"x" * (main.MB + 1)).status_code == 413


# ---------- sessions ----------

def test_idle_session_is_not_revived_by_a_public_page():
    secret = person("asha")
    c = browser()
    sign_in(c, "asha", secret)
    for s in auth._sessions.values():
        s["seen"] -= 2 * 3600
    c.get("/styles.css")
    assert c.get("/api/me").status_code == 401


def test_last_sign_in_and_warnings():
    asha, bala = person("asha", admin=True), person("bala")
    c = browser()
    assert sign_in(c, "bala", bala).status_code == 200
    assert c.get("/api/me").json()["before"] is None
    for _ in range(3):
        sign_in(browser(OUTSIDE), "bala", bala, "wrong-wrong-wrong")
    sign_in(browser(("198.51.100.7", 1)), "bala", bala)
    sign_in(c, "bala", bala)
    before = c.get("/api/me").json()["before"]
    assert before["address"] == "198.51.100.7" and before["failed"] == 0
    for _ in range(8):
        sign_in(browser(OUTSIDE), "bala", bala, "wrong-wrong-wrong")
    a = browser()
    sign_in(a, "asha", asha)
    w = a.get("/api/people").json()["warnings"]
    assert w["accounts"][0]["who"] == "bala" and w["accounts"][0]["tries"] >= 5
    assert any(p["address"] == "198.51.100.7" for p in w["new_places"])


# ---------- someone with an account ----------

def test_only_the_approver_manages_people():
    asha, bala = person("asha", admin=True), person("bala")
    b, a = browser(), browser()
    sign_in(b, "bala", bala)
    for path, body in (("remove", {"username": "asha"}), ("sign-out-all", {}),
                       ("requests", {"open": False}), ("check", {}),
                       ("decide", {"id": "x", "approve": True})):
        assert b.post(f"/api/people/{path}", json=body).status_code == 403
    assert b.get("/api/people").status_code == 403
    sign_in(a, "asha", asha)
    assert a.post("/api/people/remove", json={"username": "asha"}).status_code == 400
    assert a.post("/api/people/remove", json={"username": "bala"}).status_code == 200
    assert b.get("/api/me").status_code == 401  # signed out at once


def test_ocr_settings_cannot_add_options_to_tesseract():
    evil = 'abc" --tessdata-dir \\\\evil\\share\t-c\u00a0debug_file=C:\\x.bat \n\u2003-c a=b\\'
    s = ocr.Settings({"whitelist": evil, "psm": "6 --x", "oem": "1;", "language": "en --y"})
    for posix in (True, False):  # pytesseract uses posix=False on Windows
        args = shlex.split(s.tesseract_config(), posix=posix)
        assert len(args) == 6 and args[4] == "-c" and args[5].startswith("tessedit_char_whitelist=")


def test_playlists_and_other_formats_are_not_opened(tmp_path):
    (tmp_path / "secret.wav").write_bytes(tone())
    for name, text in (("a.mp4", "ffconcat version 1.0\nfile secret.wav\n"),
                       ("b.ts", "#EXTM3U\n#EXTINF:10,\nsecret.wav\n#EXT-X-ENDLIST\n")):
        (tmp_path / name).write_text(text)
        with pytest.raises(ValueError):
            media.load_audio(str(tmp_path / name))
    assert len(media.load_audio(str(tmp_path / "secret.wav"))) == pytest.approx(16000, abs=50)

    for name, data in (("a.pdf", b'<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"/>'),
                       ("b.png", b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 9 9\n%%EOF\n")):
        (tmp_path / name).write_bytes(data)
        events = list(ocr.process_stream(str(tmp_path / name), name, {"mode": "ocr"}))
        assert "error" in json.dumps(events) and not any(
            e.get("page", {}).get("text") for e in events)


def test_long_recordings_are_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "MAX_AUDIO_HOURS", 2 / 3600)
    (tmp_path / "long.wav").write_bytes(tone(5))
    with pytest.raises(ValueError, match="at most"):
        media.load_audio(str(tmp_path / "long.wav"))


def test_only_the_chosen_parts_are_read(tmp_path, monkeypatch):
    path = str(tmp_path / "a.wav")
    Path(path).write_bytes(tone(5))
    whole = media.load_audio(path)
    assert (media.load_audio(path, [(1.5, 3)]) == whole[24000:48000]).all()
    assert (media.load_audio(path, [(4, None)]) == whole[64000:]).all()
    joined = media.load_audio(path, [(0.5, 1), (2, 2.01), (4.5, None)])
    assert (joined == np.concatenate([whole[8000:16000], whole[32000:32160], whole[72000:]])).all()
    with pytest.raises(ValueError, match="after the end"):
        media.load_audio(path, [(9, None)])
    monkeypatch.setattr(media, "MAX_AUDIO_HOURS", 4 / 3600)
    assert len(media.load_audio(path, [(0, 2)])) == 32000  # the rest is never read


def test_chosen_parts_are_checked_and_times_fit_the_recording(monkeypatch):
    c, seen = browser(), []
    sign_in(c, "asha", person("asha"))

    def fake(path, parts, **_):
        seen.append(parts)
        for a, b in ((0.1, 1.5), (1.5, 2.2)):
            yield {"type": "segment", "start": a, "end": b, "text": "x", "tanglish": ""}

    monkeypatch.setattr(main.transcription, "transcribe_stream", fake)

    def send(**part):
        return c.post("/api/transcribe", files={"file": ("a.wav", tone())}, data=part)

    for start, end in (("3", "2"), ("-1", "2"), ("nan", "2"), ("0", "nan"), ("0", "inf"), ("inf", ""),
                       ("0,3", "2"), ("0,1", "2,3"), ("4,0", "5,1"), ("0,3", ",4"), ("x", "")):
        assert send(start=start, end=end).status_code == 400, (start, end)

    def times(**part):
        lines = [json.loads(x) for x in send(**part).text.splitlines()]
        return [(x["start"], x["end"]) for x in lines if x["type"] == "segment"]

    assert times(start="2.5,10", end="4,") == [(2.6, 4), (10, 10.7)]
    assert times(start="2.5") == [(2.6, 4), (4, 4.7)]
    assert times() == [(0.1, 1.5), (1.5, 2.2)]
    assert seen == [[(2.5, 4), (10, None)], [(2.5, None)], None]


def test_edited_audio_has_the_kept_parts_and_leaves_no_files():
    c = browser()
    files = {"file": ("a.wav", tone(5))}
    assert c.post("/api/audio", files=files).status_code == 401
    sign_in(c, "asha", person("asha"))
    r = c.post("/api/audio", files=files, data={"kind": "wav", "start": "0.5,4", "end": "2,"})
    with wave.open(io.BytesIO(r.content)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getnframes()) == (8000, 1, 20000)
        assert w.readframes(20000) == b"\x00\x20" * 20000
    r = c.post("/api/audio", files=files, data={"start": "1", "end": "3"})
    assert r.headers["content-type"] == "audio/mpeg" and 10000 < len(r.content) < 40000
    for bad in ({"kind": "exe"}, {"start": "9"}, {"start": "3", "end": "2"}):
        assert c.post("/api/audio", files=files, data=bad).status_code == 400, bad
    assert c.post("/api/audio", files={"file": ("a.wav", b"#EXTM3U\nx.wav")}).status_code == 400
    assert not list(main.WORK_DIR.glob("*.*"))


def test_pdf_is_only_text():
    c = browser()
    assert c.post("/api/transcript/pdf", json={"items": [{"text": "x"}]}).status_code == 401
    sign_in(c, "asha", person("asha"))
    text = '<img src="/etc/passwd"><a href="http://x.test/">link</a> \u0bb5\u0ba3\u0b95\u0bcd\u0b95\u0bae\u0bcd'
    r = c.post("/api/transcript/pdf", json={"items": [{"title": "<h1>t", "text": text}] * 2})
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    with ocr.fitz.open("pdf", r.content) as doc:
        assert '<imgsrc="/etc/passwd">' in "".join(doc[0].get_text().split())
        assert not doc[0].get_images() and not doc[0].get_links()
        assert {"NotoSansRegular", "NotoSansTamilRegular"} <= {f[3].split("+")[-1].replace(" ", "") for f in doc[0].get_fonts()}
    assert c.post("/api/transcript/pdf", json={"items": []}).status_code == 422


def test_one_person_cannot_use_every_place():
    with main._job("a") as p1, main._job("a") as p2, main._job("a") as p3, main._job("a") as p4:
        assert (p1, p2, p3) == (None, None, None) and "several" in p4
        with main._job("b") as q:
            assert q is None
    assert not main._jobs


def test_uploads_are_deleted_and_errors_hide_folders(monkeypatch):
    secret = person("asha")
    c = browser()
    sign_in(c, "asha", secret)
    seen = []

    def broken(path, **_):
        seen.append(path)
        raise RuntimeError(f"cannot open '{path}' or C:\\Users\\someone\\file.wav")
        yield

    monkeypatch.setattr(main.transcription, "transcribe_stream", broken)
    r = c.post("/api/transcribe", files={"file": ("a.wav", tone())})
    assert r.status_code == 200 and seen and not Path(seen[0]).exists()
    assert "someone" not in r.text and Path(seen[0]).name not in r.text
    assert not list(main.WORK_DIR.glob("*.wav"))


# ---------- pages ----------

def test_pages_run_only_script_files():
    policy = main.SECURITY_HEADERS["Content-Security-Policy"]
    assert "script-src 'self';" in policy
    for page in (ROOT / "frontend").glob("*.html"):
        text = page.read_text(encoding="utf-8")
        assert not re.search(r"<script(?![^>]*\bsrc=)", text), page.name
        assert not re.search(r"\son\w+=", text), page.name
    for name in ("login.html", "account.html"):
        text = (ROOT / "frontend" / name).read_text(encoding="utf-8")
        for asset in re.findall(r'(?:src|href)="([\w.]+\.(?:js|css))', text):
            assert f"/{asset}" in main.PUBLIC_PATHS, asset


# ---------- backups of the accounts file ----------

def test_accounts_are_backed_up_each_day(tmp_path, monkeypatch):
    here, second = tmp_path / "backups", tmp_path / "second"
    here.mkdir(), second.mkdir()
    monkeypatch.setattr(auth, "BACKUPS", here)
    monkeypatch.setenv("BACKUP_DIR", str(second))
    for n in range(35):
        (here / f"users-2020-01-{n:02d}.json").write_text("{}")
    person("asha")
    today = f"users-{time.strftime('%Y-%m-%d')}.json"
    for folder in (here, second):
        assert (folder / today).read_bytes() == auth.USERS_FILE.read_bytes()
    assert len(list(here.iterdir())) == auth.KEEP_BACKUPS
    assert auth.backup_status() == {"last": today[6:16], "problem": "", "second": True}

    # A damaged or empty file never takes the place of a good copy.
    good = (here / today).read_bytes()
    for bad in ("{", '{"users": {}}'):
        auth.USERS_FILE.write_text(bad)
        auth.back_up_users()
        assert (here / today).read_bytes() == good


def test_failed_backup_is_reported_and_does_not_stop_sign_in(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "BACKUPS", tmp_path / "backups")
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "unplugged"))
    secret = person("asha", admin=True)
    c = browser()
    assert sign_in(c, "asha", secret).status_code == 200
    assert "second folder" in c.get("/api/people").json()["backup"]["problem"]
    assert not (tmp_path / "unplugged").exists()
