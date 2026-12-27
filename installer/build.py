"""
Builds the installers: Speech-Elf-Setup.exe on Windows, Speech-Elf.dmg on a Mac with an
Apple chip. Run it on the kind of computer the installer is for, with any Python 3.11 or
later that has Pillow (for the icon):

    python installer/build.py 1.0.0

It needs Inno Setup and Tesseract on Windows, and Homebrew's tesseract and dylibbundler
on a Mac. .github/workflows/installers.yml does all of this. On Linux it only puts the
folder together, to try it out.

Everything downloaded here is checked against the hashes below.
"""

import hashlib
import platform
import plistlib
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = ROOT / "build"
WINDOWS, MAC = sys.platform == "win32", sys.platform == "darwin"

PYTHON = "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18+20261215-{}-install_only_stripped.tar.gz"
PYTHONS = {
    "win32": ("x86_64-pc-windows-msvc", "8eeb270d51cc9cd544cb6c314719f170b251859b61016ec7915494d016ef5932"),
    "darwin": ("aarch64-apple-darwin", "d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8"),
    "linux": ("x86_64-unknown-linux-gnu", "ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7"),
}
ENGLISH = ("https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl",
           "1932429db727d4bff3deed6b34cfc05df17794f4a52eeb26cf8928f7c1a0fb85")
TESSDATA = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/{}.traineddata"
PAGES = {"eng": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
         "tam": "d02fbec24be4b07e32e80d0ccfc3b6b67a3c5d61c9d0a7c8532677990912c6ec",
         "osd": "9cf5d576fcc47564f11265841e5ca839001e7e6f38ff7f7aacf46d15a96b00ff"}
ESPEAK = "espeakng-loader==0.2.4"
# Only for EasyOCR, which can't read Tamil, and for models that aren't offered here.
LEFT_OUT = {"easyocr", "imageio", "lazy-loader", "ninja", "pyclipper", "python-bidi", "safetensors",
            "scikit-image", "sentencepiece", "shapely", "tifffile", "torchaudio", "torchvision", "transformers"}


def fetch(address: str, sha: str, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(address) as r, open(target, "wb") as f:
        shutil.copyfileobj(r, f)
    found = hashlib.sha256(target.read_bytes()).hexdigest()
    if found != sha:
        sys.exit(f"{address} has changed: {found}")
    return target


def run(*command) -> None:
    print("+", *command, flush=True)
    subprocess.run([str(c) for c in command], check=True)


def put_together(folder: Path) -> None:
    """Everything the installed version needs, in one folder."""
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    work = OUT / "work"

    kind, sha = PYTHONS[sys.platform]
    with tarfile.open(fetch(PYTHON.format(kind), sha, work / "python.tar.gz")) as tar:
        tar.extractall(folder, filter="tar")  # makes the folder "python"
    python = folder / "python" / ("python.exe" if WINDOWS else "bin/python3")

    lines = (ROOT / "backend" / "requirements.txt").read_text(encoding="utf-8").splitlines()
    wanted = [line for line in lines if line and line[0] != "#" and line.split("==")[0] not in LEFT_OUT]
    (work / "requirements.txt").write_text("\n".join([*wanted, ESPEAK]) + "\n", encoding="utf-8")
    english = fetch(*ENGLISH, work / ENGLISH[0].rsplit("/", 1)[1])
    pip = [python, "-s", "-m", "pip", "install", "--no-cache-dir", "--no-deps", "--only-binary", ":all:",
           "--disable-pip-version-check", "-q"]
    run(*pip, "-r", work / "requirements.txt")
    run(*pip, english)

    run(python, "-s", "-c", "import stanza, sys; stanza.download('ta', model_dir=sys.argv[1], "
        "processors='tokenize,pos,lemma', verbose=False)", folder / "stanza")

    app = folder / "app"
    for part in ("backend", "frontend"):
        shutil.copytree(ROOT / part, app / part, ignore=shutil.ignore_patterns(
            "models", "__pycache__", "*.pyc", "compare_models.py"))
    for file in ("LICENSE", "README.md"):
        shutil.copy(ROOT / file, app)
    shutil.copy(HERE / "THIRD-PARTY.txt", app)
    shutil.copy(HERE / "start.py", folder)

    tools = folder / "tools" / "tesseract"
    tools.mkdir(parents=True)
    if WINDOWS:
        source = Path(r"C:\Program Files\Tesseract-OCR")
        for file in [source / "tesseract.exe", *source.glob("*.dll")]:
            shutil.copy(file, tools)
    elif MAC:
        binary = Path(shutil.which("tesseract")).resolve()
        (tools / "bin").mkdir()
        shutil.copy(binary, tools / "bin")
        (tools / "bin" / "tesseract").chmod(0o755)
        run("dylibbundler", "-of", "-b", "-cd", "-x", tools / "bin" / "tesseract",
            "-d", tools / "lib", "-p", "@executable_path/../lib/")
    if WINDOWS or MAC:
        for name, sha in PAGES.items():
            fetch(TESSDATA.format(name), sha, tools / "tessdata" / f"{name}.traineddata")
        # pytesseract asks for its tables with these small settings files.
        configs = tools / "tessdata" / "configs"
        configs.mkdir()
        (configs / "tsv").write_text("tessedit_create_tsv 1\n")
        (configs / "hocr").write_text("tessedit_create_hocr 1\nhocr_font_info 0\n")
        (configs / "pdf").write_text("tessedit_create_pdf 1\n")
        font = next(p for p in ([source / "tessdata" / "pdf.ttf"] if WINDOWS else
                                binary.parent.parent.glob("share/tessdata/pdf.ttf")) if p.is_file())
        shutil.copy(font, tools / "tessdata")

    for cache in folder.rglob("__pycache__"):
        shutil.rmtree(cache)
    # Made now, because the installed version can't write to its own folder.
    subprocess.run([str(python), "-m", "compileall", "-q", "-j", "0", "--invalidation-mode",
                    "unchecked-hash", str(folder)], check=False, stdout=subprocess.DEVNULL)


def windows(version: str) -> None:
    from PIL import Image

    folder = OUT / "Speech Elf"
    put_together(folder)
    Image.open(HERE / "icon.png").save(folder / "icon.ico", sizes=[(s, s) for s in (16, 32, 48, 64, 128, 256)])
    run(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe", "/Qp", f"/DVersion={version}",
        f"/DFolder={folder}", f"/O{OUT}", HERE / "windows.iss")


def mac(version: str) -> None:
    from PIL import Image

    if platform.machine() != "arm64":
        sys.exit("This needs a Mac with an Apple chip.")
    disk = OUT / "disk"
    shutil.rmtree(disk, ignore_errors=True)
    contents = disk / "Speech Elf.app" / "Contents"
    put_together(contents / "Resources")
    Image.open(HERE / "icon.png").save(contents / "Resources" / "icon.icns")
    (contents / "MacOS").mkdir()
    start = contents / "MacOS" / "speech-elf"
    start.write_text('#!/bin/sh\ncd "$(dirname "$0")/../Resources" || exit 1\n'
                     'exec ./python/bin/python3 -s start.py\n')
    start.chmod(0o755)
    # Homebrew's Tesseract needs the macOS version that it was installed on, or later.
    with open(contents / "Info.plist", "wb") as f:
        plistlib.dump({
            "CFBundleName": "Speech Elf", "CFBundleDisplayName": "Speech Elf",
            "CFBundleIdentifier": "xyz.speechelf.app", "CFBundleExecutable": "speech-elf",
            "CFBundleIconFile": "icon", "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": version, "CFBundleVersion": version,
            "LSMinimumSystemVersion": platform.mac_ver()[0].split(".")[0] + ".0", "NSHighResolutionCapable": True}, f)
    # Without a paid Apple certificate ("-"), macOS asks the person to allow it once.
    sign = ["codesign", "--force", "--timestamp=none", "-s", "-"]
    inside = [p for p in (contents / "Resources").rglob("*") if p.is_file() and not p.is_symlink()
              and (p.suffix in (".so", ".dylib") or (p.stat().st_mode & 0o111 and _is_program(p)))]
    for n in range(0, len(inside), 200):
        run(*sign, *inside[n:n + 200])
    run(*sign, disk / "Speech Elf.app")
    run("codesign", "--verify", "--strict", disk / "Speech Elf.app")
    (disk / "Applications").symlink_to("/Applications")
    for attempt in range(6):
        try:
            run("hdiutil", "create", "-ov", "-volname", "Speech Elf", "-srcfolder", disk, "-fs", "APFS",
                "-format", "ULMO", OUT / "Speech-Elf.dmg")
            break
        except subprocess.CalledProcessError:  # "Resource busy" while macOS scans the new disk
            if attempt == 5:
                raise
            time.sleep(20)


def _is_program(path: Path) -> bool:
    with open(path, "rb") as f:
        return f.read(4) in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")


if __name__ == "__main__":
    version = sys.argv[1] if len(sys.argv) > 1 else "0.0.0"
    if WINDOWS:
        windows(version)
    elif MAC:
        mac(version)
    else:
        put_together(OUT / "Speech Elf")
