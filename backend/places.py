"""
Where things are kept. Started with run.bat, everything is in this folder. The version
with an installer can't write to its own folder, so it names others (see installer/start.py).
"""

import os
from pathlib import Path

# Set by the installed version: it brings all it needs, and never downloads by itself.
INSTALLED = bool(os.environ.get("SPEECH_ELF_INSTALLED"))
MODELS = Path(os.environ.get("SPEECH_ELF_MODELS") or Path(__file__).resolve().parent / "models")
