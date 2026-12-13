# organizer-ultra

Two skills for every AI coding agent (Claude Code, Codex, Gemini CLI, Cursor, GitHub
Copilot CLI, OpenCode, and anything that reads `~/.agents/skills`):

- **organizer-ultra** keeps the projects your agent builds organized:
  - after each version is **built and tested**, it is saved to `releases/<version>/` and the
    previous version goes to the **Recycle Bin / Trash**;
  - scratch (logs, caches, temp files, `*_old` copies, `app_v1.py` next to `app_v2.py`) is
    cleared out along the way;
  - when the project is **done**, the source code moves to `final/source/`, the finished
    build to `final/release/`, and everything else goes to the Recycle Bin / Trash.
  Nothing is ever deleted permanently, and git-tracked files are never trashed.
- **organize** turns your **GitHub stars into skills**. Star any repo that contains a
  `SKILL.md` and it gets installed into every coding agent on your machine, kept up to
  date, and removed again when you unstar it. It runs on its own (at the start of each
  Claude Code session and every 30 minutes), or on demand when you type `organize`.

---

## 🤖 For AI coding agents: how to install this

If a user gave you this repository's link, install it like this. Run the commands
yourself; they need Python 3.8+ and git, and nothing else.

**Windows (PowerShell)**
```powershell
git clone --depth 1 https://github.com/Paradox-ultra/organizer-ultra.git "$HOME\.organizer-ultra\src"
python "$HOME\.organizer-ultra\src\install.py"
```

**macOS / Linux**
```sh
git clone --depth 1 https://github.com/Paradox-ultra/organizer-ultra.git ~/.organizer-ultra/src
python3 ~/.organizer-ultra/src/install.py
```

(If `~/.organizer-ultra/src` already exists, run `git -C ~/.organizer-ultra/src pull` instead
of cloning.)

The installer:
1. copies both skills into every agent skills folder it finds (`~/.claude/skills`,
   `~/.codex/skills`, `~/.gemini/skills`, `~/.cursor/skills`, `~/.copilot/skills`,
   `~/.config/opencode/skills`) and always into `~/.agents/skills`;
2. turns on automatic star sync: a Claude Code `SessionStart` hook (only if Claude Code is
   installed) and a scheduled task (Windows Task Scheduler / cron) every 30 minutes;
3. syncs the user's starred repos once, using the GitHub CLI login (`gh`), or
   `GITHUB_TOKEN`, or the public API.

Then tell the user what was installed (the installer prints it) and that new agent
sessions will see the skills. Options: `--no-auto` (no hook / scheduled task),
`--no-sync`, `--every 60` (sync interval in minutes), `--uninstall`.

One-liners for humans:
```powershell
irm https://raw.githubusercontent.com/Paradox-ultra/organizer-ultra/main/install.ps1 | iex
```
```sh
curl -fsSL https://raw.githubusercontent.com/Paradox-ultra/organizer-ultra/main/install.sh | sh
```

Other ways in, if you prefer your agent's own installer (these give you the skills, but not
the automatic star sync; run `install.py` for that):
- Claude Code plugin: `/plugin marketplace add Paradox-ultra/organizer-ultra`, then
  `/plugin install organizer-ultra@organizer-ultra`
- Gemini CLI extension: `gemini extensions install https://github.com/Paradox-ultra/organizer-ultra`
- Any agent using the `skills` CLI: `npx skills add Paradox-ultra/organizer-ultra`

---

## Using it

You normally do not run anything: the agent reads the skills and uses them at the right
moments. You can also ask directly ("release this version", "clean up the project",
"the project is done, finalize it", "organize").

### organizer-ultra (`skills/organizer-ultra/scripts/tidy.py`)

| Command | When |
|---|---|
| `tidy.py release --test "npm test"` | after a version is built; runs the tests, refuses if they fail, saves `releases/vN/`, trashes older versions |
| `tidy.py release --tested --build .` | project without a build step; tests already run |
| `tidy.py clean [--deps] [--dry-run]` | clear logs, caches, temp files, stale copies |
| `tidy.py finalize` / `finalize --apply` | preview, then do the end-of-project hand-off |
| `tidy.py status` | what it detects (build folder, releases, scratch) |

Per-project settings live in an optional `.organizer.json`:

```json
{ "build": "dist", "test": "npm test", "keep_versions": 1, "keep": ["docs/**"], "junk": ["*.prof"] }
```

After `finalize --apply` the project folder looks like:

```
my-project/
└── final/
    ├── source/      # your code (+ .git history), nothing else
    ├── release/     # the last released build
    └── FINAL.json   # what was kept and what went to the Recycle Bin
```

Every trashed path is logged in `~/.organizer-ultra/trash-log.jsonl`.

### organize (`skills/organize/scripts/organize.py`)

| Command | What it does |
|---|---|
| `organize` (= `organize.py sync`) | install / update / remove skills from your stars |
| `organize.py list` | skills it manages, and where each came from |
| `organize.py status` | login used, agents found, last sync, automation |
| `organize.py automate [--off]` | turn automatic sync on / off |
| `organize.py uninstall` | remove all of it |

The installed copy lives at `~/.organizer-ultra/bin/organize.py`.

How it decides what to install: every starred repo is scanned (one API call, cached until
the repo changes) for `SKILL.md` files; only the folders holding them are fetched with a
shallow sparse clone, and each is copied into every agent's skills folder. A skill folder
that organize did not create is never overwritten or removed. To ignore one starred repo,
add it to `"exclude"` in `~/.organizer-ultra/config.json`.

> Starring a repo now means installing its skills into your agents. Star repos you trust,
> just as you would install an extension.

## Development

```sh
python -m unittest discover -s tests -v
```

MIT licensed.
