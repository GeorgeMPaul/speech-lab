"""
Speech Elf — are there security updates for the parts it is built from?

Asks PyPI, where the packages come from, about each exact version in
requirements.txt. It sends package names and versions only. run.bat does this
once a week; to do it now:

    .venv\\Scripts\\python backend\\check_updates.py
"""

import json
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
STAMP = HERE.parent / "logs" / "updates-checked.txt"

# Known problems in parts that Speech Elf doesn't use.
NOT_USED_HERE = {
    "GHSA-p9cj-vqc4-6qf6": "only the 'transformers serve' web server",
    "CVE-2026-145808": "only the 'transformers serve' web server",
}


def ask(package: tuple[str, str]) -> list[str]:
    name, version = package
    for attempt in range(4):  # one lost connection among a hundred is common
        try:
            with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=20) as r:
                found = json.load(r).get("vulnerabilities") or []
            break
        except urllib.error.HTTPError:
            raise
        except (OSError, ValueError):
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)
    return [v["id"] for v in found if v.get("fixed_in") and not v.get("withdrawn")
            and not NOT_USED_HERE.keys() & {v["id"], *(v.get("aliases") or [])}]


def main() -> int:
    if "--weekly" in sys.argv and STAMP.exists() and time.time() - STAMP.stat().st_mtime < 7 * 86400:
        return 0
    text = (HERE / "requirements.txt").read_text(encoding="utf-8")
    packages = re.findall(r"(?m)^([\w.-]+)==([\w.]+)", text)
    print("Checking for security updates...")
    try:
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(ask, packages))
    except (OSError, ValueError) as e:
        print(f"Could not check for security updates ({type(e).__name__}). Is the internet on?")
        return 2
    STAMP.parent.mkdir(exist_ok=True)
    STAMP.touch()
    bad = [(n, v, ids) for (n, v), ids in zip(packages, results) if ids]
    if not bad:
        print(f"No known security problems in the {len(packages)} packages.")
        return 0
    print("\n  SECURITY UPDATES ARE AVAILABLE for:")
    for name, version, ids in bad:
        print(f"    {name} {version}  ({len(ids)} known problem{'s' * (len(ids) > 1)}, e.g. {ids[0]})")
    print("  Get the newest Speech Elf from GitHub. If it still says this, tell whoever\n"
          "  maintains it. Turn public access off (go-private.bat) until it is done.\n")
    return 1


if __name__ == "__main__":
    sys.exit(main())
