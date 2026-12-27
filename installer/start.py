"""
The small Speech Elf window of the installed version: starts the app, opens it in the
browser, and stops it when the window is closed.

Next to this file are the folders that build.py puts there: app, python, stanza, tools.
What people make, and the speech models, go in their own folder instead (see HOME).
"""

import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
WINDOWS, MAC = sys.platform == "win32", sys.platform == "darwin"
# Always the same, because the browser keeps saved transcripts apart for each address.
PORT = int(os.environ.get("SPEECH_ELF_PORT", "8747"))
ADDRESS = f"http://localhost:{PORT}"
if WINDOWS:
    HOME = Path(os.environ["LOCALAPPDATA"]) / "Speech Elf"
elif MAC:
    HOME = Path.home() / "Library" / "Application Support" / "Speech Elf"
else:
    HOME = Path.home() / ".local" / "share" / "speech-elf"
HOME = Path(os.environ.get("SPEECH_ELF_HOME") or HOME)


def settings(key: str) -> dict[str, str]:
    """The surroundings the app runs in. It gets no way to look anything up online."""
    env = {**os.environ, "SPEECH_ELF_INSTALLED": "1", "SPEECH_ELF_SETUP_KEY": key,
           "SPEECH_ELF_DATA": str(HOME), "SPEECH_ELF_MODELS": str(HOME / "models"),
           "STANZA_RESOURCES_DIR": str(HERE / "stanza"),
           "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1",
           "PYTHONNOUSERSITE": "1", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    tesseract = HERE / "tools" / "tesseract" / ("tesseract.exe" if WINDOWS else "bin/tesseract")
    if tesseract.is_file():
        env["TESSERACT_CMD"] = str(tesseract)
        env["TESSDATA_PREFIX"] = str(HERE / "tools" / "tesseract" / "tessdata")
    try:
        import espeakng_loader
        env["PHONEMIZER_ESPEAK_LIBRARY"] = espeakng_loader.get_library_path()
        env["ESPEAK_DATA_PATH"] = str(Path(espeakng_loader.get_data_path()).parent)
    except ImportError:
        pass
    own = HOME / "config.env"  # for settings that the README describes
    if own.is_file():
        for line in own.read_text(encoding="utf-8").splitlines():
            name, sign, value = line.partition("=")
            if sign and not name.strip().startswith("#"):
                env[name.strip()] = value.strip()
    return env


def serve() -> None:
    """The app itself, in its own process. It ends when the window does, even after a crash."""
    def watch():
        if WINDOWS:
            # Not by reading stdin: while that waits, Windows can't load the speech libraries.
            import ctypes
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.restype = ctypes.c_void_p
            kernel.WaitForSingleObject.argtypes = ctypes.c_void_p, ctypes.c_ulong
            window = kernel.OpenProcess(0x00100000, False, int(sys.argv[-1]))  # SYNCHRONIZE
            if window:
                kernel.WaitForSingleObject(window, 0xFFFFFFFF)
        else:
            while sys.stdin.buffer.read(1):
                pass
        os._exit(0)
    threading.Thread(target=watch, daemon=True).start()
    os.chdir(HERE / "app" / "backend")
    sys.path.insert(0, os.getcwd())
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=PORT, log_level="warning")


def start(key: str) -> subprocess.Popen:
    HOME.mkdir(parents=True, exist_ok=True)
    if not WINDOWS:
        HOME.chmod(0o700)
    python = Path(sys.executable)
    if WINDOWS:  # pythonw has no output to write to the log
        python = python.with_name("python.exe")
    log = open(HOME / "server.log", "w", encoding="utf-8")
    return subprocess.Popen(
        [str(python), "-s", str(Path(__file__).resolve()), "--serve", str(os.getpid())],
        env=settings(key), stdin=subprocess.DEVNULL if WINDOWS else subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0)


def answers() -> bool:
    """Whether Speech Elf, and not some other program, is at this address."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/login.html", timeout=2) as r:
            return b"Speech Elf" in r.read(4000)
    except OSError:
        return False


def is_set_up() -> bool:
    return (HOME / "users.json").is_file() and any((HOME / "models").glob("whisper-*/model.bin"))


def window() -> None:
    import tkinter as tk
    from tkinter import messagebox

    key = secrets.token_urlsafe(32)
    if answers():  # its window is open already
        webbrowser.open(ADDRESS)
        return
    app = start(key)

    if WINDOWS:  # sharp text on screens with enlarged text
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    root = tk.Tk()
    root.title("Speech Elf")
    if WINDOWS:
        root.iconbitmap(str(HERE / "icon.ico"))
    root.configure(bg="#0f1918", padx=28, pady=22)
    root.resizable(False, False)
    tk.Label(root, text="Speech Elf", font=("Georgia", 22, "italic"), fg="#f3faf8",
             bg="#0f1918").pack()
    said = tk.StringVar(value="Starting. This can take a minute.")
    tk.Label(root, textvariable=said, fg="#cfe5e1", bg="#0f1918", wraplength=300,
             justify="center", pady=12).pack()

    def show():
        webbrowser.open(ADDRESS if is_set_up() else f"{ADDRESS}/setup.html#{key}")

    def forgot():
        webbrowser.open(f"{ADDRESS}/setup.html?reset#{key}")

    def models():
        webbrowser.open(f"{ADDRESS}/setup.html?models#{key}")

    button = tk.Button(root, text="Open Speech Elf", command=show, state="disabled", padx=14, pady=6)
    button.pack(fill="x")
    lost = tk.Button(root, text="Forgot password or new phone", command=forgot, state="disabled",
                     padx=14, pady=6)
    lost.pack(fill="x", pady=(8, 0))
    more = tk.Button(root, text="Speech models", command=models, state="disabled", padx=14, pady=6)
    more.pack(fill="x", pady=(8, 0))

    def leave():
        if app.poll() is None and not messagebox.askokcancel(
                "Speech Elf", "Stop Speech Elf? Anything it is still transcribing will be lost."):
            return
        stop(app)
        root.destroy()

    tk.Button(root, text="Stop and close", command=leave, padx=14, pady=6).pack(fill="x", pady=(8, 0))
    root.protocol("WM_DELETE_WINDOW", leave)
    if MAC:
        root.createcommand("tk::mac::Quit", leave)

    ready = threading.Event()

    def wait():
        while app.poll() is None and not ready.is_set():
            if answers():
                ready.set()
            time.sleep(0.5)

    threading.Thread(target=wait, daemon=True).start()
    began = time.time()

    def look():
        if app.poll() is not None:
            button["state"] = lost["state"] = more["state"] = "disabled"
            said.set("Speech Elf has stopped. Close this window and start it again. If that "
                     f"doesn't help, send this file to the administrator:\n{HOME / 'server.log'}")
            return
        if ready.is_set() and str(button["state"]) == "disabled":
            button["state"] = lost["state"] = more["state"] = "normal"
            said.set("Running. Keep this window open while you use Speech Elf in the browser.")
            show()
        elif not ready.is_set() and time.time() - began > 60:
            said.set("Still starting. The first time takes longest.")
        root.after(500, look)

    look()
    root.mainloop()
    stop(app)


def stop(app: subprocess.Popen) -> None:
    if app.poll() is None:
        app.terminate() if WINDOWS else app.stdin.close()
        try:
            app.wait(5)
        except subprocess.TimeoutExpired:
            app.kill()


if __name__ == "__main__":
    serve() if "--serve" in sys.argv else window()
