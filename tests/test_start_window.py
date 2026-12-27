"""The program that starts and stops the installed version. Run: python -m pytest tests"""

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WINDOW = """
import sys, time
sys.path.insert(0, sys.argv[1])
import start
app = start.start("a-key")
while app.poll() is None and not start.answers():
    time.sleep(0.2)
print("up" if start.answers() else "ended", flush=True)
time.sleep(600)
"""


def test_it_answers_and_ends_with_its_window(tmp_path):
    for part in ("backend", "frontend"):
        shutil.copytree(ROOT / part, tmp_path / "app" / part,
                        ignore=shutil.ignore_patterns("models", "__pycache__"))
    shutil.copy(ROOT / "installer" / "start.py", tmp_path)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    window = subprocess.Popen(
        [sys.executable, "-c", WINDOW, str(tmp_path)], stdout=subprocess.PIPE, text=True,
        env={**os.environ, "SPEECH_ELF_HOME": str(tmp_path / "home"), "SPEECH_ELF_PORT": str(port)})
    try:
        said = []
        reader = threading.Thread(target=lambda: said.append(window.stdout.readline().strip()), daemon=True)
        reader.start()
        reader.join(120)
        assert said == ["up"], (tmp_path / "home" / "server.log").read_text(encoding="utf-8")
    finally:
        window.kill()  # as after a crash: nothing tells the app to stop
        window.wait()
    for _ in range(100):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)):
                return
        time.sleep(0.1)
    raise AssertionError("it kept running without its window")
