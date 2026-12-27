"""The first start of the installed version. Run: python -m pytest tests"""

import hashlib
import http.server
import threading
import time

import pytest
from test_security import PASSWORD, TestClient, auth, main

import first_start
import places

KEY = {"X-Setup-Key": "the-key"}


@pytest.fixture
def web(monkeypatch, tmp_path):
    for file in (auth.USERS_FILE, auth.REQUESTS_FILE):
        file.unlink(missing_ok=True)
    auth._used_steps.clear()
    auth._drafts.clear()
    monkeypatch.setattr(first_start, "TOKEN", "the-key")
    monkeypatch.setattr(places, "MODELS", tmp_path / "models")
    monkeypatch.setattr(main, "PUBLIC_PATHS", main.PUBLIC_PATHS | first_start.PATHS)
    before = list(main.app.router.routes)
    main.app.include_router(first_start.router)
    main.app.router.routes.insert(0, main.app.router.routes.pop())  # before the pages
    yield TestClient(main.app, base_url="http://localhost", client=("127.0.0.1", 5000), follow_redirects=False)
    main.app.router.routes[:] = before


def first_account(web, name="slp"):
    draft = web.post("/api/setup/account", headers=KEY, json={"username": name, "password": PASSWORD})
    if draft.status_code != 200:
        return draft
    code = auth.totp_code(draft.json()["key"], int(time.time()) // 30)
    return web.post("/api/setup/account/confirm", headers=KEY, json={"id": draft.json()["id"], "code": code})


def test_without_the_window_there_is_no_setup():
    c = TestClient(main.app, base_url="http://localhost", client=("127.0.0.1", 5000), follow_redirects=False)
    assert c.get("/setup.html").status_code == 303 or c.get("/setup.html").is_redirect
    assert c.get("/api/setup", headers=KEY).status_code == 401
    assert c.get("/api/setup", headers={"X-Setup-Key": ""}).status_code == 401


def test_setup_needs_the_key(web):
    assert web.get("/api/setup").status_code == 403
    assert web.get("/api/setup", headers={"X-Setup-Key": "wrong"}).status_code == 403
    assert web.post("/api/setup/account", json={"username": "x", "password": PASSWORD}).status_code == 403
    assert web.post("/api/setup/download", json={"whisper": "small"}).status_code == 403


def test_only_the_first_account_is_free(web):
    assert first_account(web).status_code == 200
    assert auth.is_admin("slp")
    assert first_account(web, "second").status_code == 409
    assert not auth.load_users().get("second")


def test_an_account_can_not_slip_in_while_the_first_is_made(web):
    drafts = [web.post("/api/setup/account", headers=KEY, json={"username": n, "password": PASSWORD}).json()
              for n in ("one", "two")]
    answers = [web.post("/api/setup/account/confirm", headers=KEY, json={
        "id": d["id"], "code": auth.totp_code(d["key"], int(time.time()) // 30)}).status_code for d in drafts]
    assert answers == [200, 409]
    assert list(auth.load_users()) == ["one"]


def test_a_new_login_from_the_window_keeps_the_rest(web):
    assert first_account(web).status_code == 200
    vault = {"wrapped": "locked"}
    auth.set_vault("slp", vault)
    old = auth.load_users()["slp"]
    ask = {"username": "SLP", "password": "another-password-77", "reset": True}
    assert web.post("/api/setup/account", json=ask).status_code == 403
    assert web.post("/api/setup/account", headers=KEY, json={**ask, "username": "nobody"}).status_code == 404
    draft = web.post("/api/setup/account", headers=KEY, json=ask).json()
    code = auth.totp_code(draft["key"], int(time.time()) // 30)
    done = web.post("/api/setup/account/confirm", headers=KEY, json={"id": draft["id"], "code": code, "reset": True})
    assert done.status_code == 200
    new = auth.load_users()["slp"]
    assert list(auth.load_users()) == ["slp"] and new["vault"] == vault and new["admin"]
    assert new["totp"] != old["totp"]


@pytest.fixture
def shop(monkeypatch):
    """A web server with one file, which breaks off the first download half-way."""
    data = bytes(range(256)) * 4000
    asked = []

    class Shop(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/gone":
                return self.send_error(404)
            begin = int((self.headers.get("Range") or "bytes=0-")[6:-1])
            asked.append(begin)
            self.send_response(206 if begin else 200)
            self.send_header("Content-Length", str(len(data) - begin))
            self.end_headers()
            self.wfile.write(data[begin:] if len(asked) > 1 else data[:len(data) // 2])

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Shop)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(first_start.time, "sleep", lambda s: None)
    first_start._state.update(running=True, done=0, total=0, now="", problems=[])
    yield f"http://127.0.0.1:{server.server_port}", data, asked
    server.shutdown()


def test_a_broken_download_goes_on_where_it_stopped(shop, tmp_path):
    address, data, asked = shop
    first_start._fetch(address + "/file", tmp_path / "file", len(data), hashlib.sha256(data).hexdigest())
    assert (tmp_path / "file").read_bytes() == data
    assert asked == [0, len(data) // 2]


def test_a_changed_file_is_never_used(shop, tmp_path):
    address, data, _ = shop
    with pytest.raises(OSError):
        first_start._fetch(address + "/file", tmp_path / "file", len(data), "0" * 64)
    assert not list(tmp_path.iterdir())


def test_one_missing_model_does_not_stop_the_others(shop, tmp_path, monkeypatch):
    address, data, _ = shop
    monkeypatch.setattr(places, "MODELS", tmp_path)
    monkeypatch.setattr(first_start, "NAMES", {"a": "A", "b": "B"})
    monkeypatch.setattr(first_start, "MODELS", {
        "a": [(address + "/gone", "f", 5, "0" * 64)],
        "b": [(address + "/file", "f", len(data), hashlib.sha256(data).hexdigest())]})
    first_start._download(["a", "b"])
    assert first_start.is_here("b") and not first_start.is_here("a")
    assert first_start._state["problems"] == ["A could not be downloaded. It isn't available at the moment."]
    assert not first_start._state["running"]


def test_every_model_file_is_pinned():
    for files in first_start.MODELS.values():
        for address, _, size, sha in files:
            assert address.startswith("https://") and "/main/" not in address
            assert size > 0 and len(sha) == 64
