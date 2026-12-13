# Instructions for AI agents

If a user pointed you at this repository and asked you to install it (or "set it up",
"add this skill"), follow **"For AI coding agents: how to install this"** in
[README.md](README.md): clone to `~/.organizer-ultra/src` and run `install.py` with
Python 3.8+. That single step installs both skills into every coding agent on the machine
and turns on automatic syncing of the user's starred GitHub repos.

If you are working *on* this repository instead:
- `skills/organizer-ultra/` – project tidy skill (`scripts/tidy.py`)
- `skills/organize/` – starred-repo skill sync (`scripts/organize.py`)
- tests: `python -m unittest discover -s tests -v`
- standard library only; keep it that way so it installs anywhere.
