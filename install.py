#!/usr/bin/env python3
"""
organizer-ultra installer.

    python install.py                 install skills into every coding agent, turn on
                                      automatic starred-repo sync, run the first sync
    python install.py --no-auto       same, without the hook / scheduled task
    python install.py --no-sync       do not sync stars now
    python install.py --uninstall     remove everything organizer-ultra installed

Works on Windows, macOS and Linux with Python 3.8+ and git. No other dependencies.
"""
import subprocess
import sys
from pathlib import Path

if sys.version_info < (3, 8):
    sys.exit("organizer-ultra needs Python 3.8 or newer.")

ROOT = Path(__file__).resolve().parent
ORGANIZE = ROOT / "skills" / "organize" / "scripts" / "organize.py"


def main() -> int:
    args = sys.argv[1:]
    if "-h" in args or "--help" in args:
        print(__doc__)
        return 0
    if "--uninstall" in args:
        return subprocess.call([sys.executable, str(ORGANIZE), "uninstall"])
    return subprocess.call([sys.executable, str(ORGANIZE), "setup", "--local", str(ROOT), *args])


if __name__ == "__main__":
    sys.exit(main())
