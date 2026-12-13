---
name: organizer-ultra
description: Keeps projects you build organized. Use after every version of a project is built AND its tests pass (snapshot it into releases/ and send the previous version to the Recycle Bin/Trash), when scratch files, logs, caches or old copies (foo_old.py, app_v1.py next to app_v2.py) pile up, and when the user says the project is done/finished/ready (move source code to final/source and the final build to final/release, send everything else to the Recycle Bin/Trash). Never deletes permanently.
---

# organizer-ultra

You keep the projects you build tidy, the way a careful engineer would: one current
release, no clutter, and a clean hand-off folder at the end. Everything removed goes
to the operating system's **Recycle Bin / Trash**, so the user can always restore it.

All work is done by one dependency-free script (Python 3.8+), in this skill's folder:

```
python <this-skill-folder>/scripts/tidy.py <command> [options]
```

(`python3` on macOS/Linux. Run it from the project folder, or pass `--project <path>`.)

## When to run what

| Moment | Command |
|---|---|
| You finished a version: it builds and **its tests pass** | `tidy.py release --test "<test command>"` |
| Same, but the tests were already run this turn and passed | `tidy.py release --tested` |
| Logs, caches, temp files or old copies have piled up | `tidy.py clean` |
| The user says the project is done / finished / final / ready to ship | `tidy.py finalize` (preview), then `tidy.py finalize --apply` |
| You want to see what the tool sees | `tidy.py status` |

### 1. After each version is built and tested: `release`

1. Build the project (e.g. `npm run build`, `cargo build --release`, `python -m build`).
2. Run `tidy.py release --test "<the project's test command>"`. The script runs the tests
   itself and refuses to touch anything if they fail. If you already ran the tests in this
   turn and they passed, use `--tested` instead. Never pass `--tested` for tests that failed
   or were not run.
3. The build output is copied to `releases/<version>/` with a `RELEASE.json` record, and
   older releases go to the Recycle Bin/Trash (only the newest is kept; `--keep N` to keep more).

Options: `--version 1.2.0` (default: next `v1`, `v2`, ...), `--build <folder>` (default:
auto-detects `dist`, `build`, `out`, `release`, `publish`, `bin`, `target/release`),
`--build .` for projects with no build step (snapshots the source files),
`--notes "..."`, `--dry-run`.

Do this without asking the user each time: it is the standing job of this skill and
everything it removes is recoverable. Mention it in one line in your reply
("Released v3; v2 moved to the Recycle Bin").

### 2. Anytime: `clean`

`tidy.py clean` sends scratch to the Recycle Bin/Trash: `*.log`, `*.tmp`, `*.bak`,
`__pycache__`, test caches, coverage output, `tmp/`, `scratch/`, `*_old*`, `* copy*`,
and superseded versioned copies (`report_v1.py` when `report_v2.py` exists).
Files tracked by git are never touched. Add `--deps` to also remove dependency folders
(`node_modules`, `.venv`, ...). Use `--dry-run` to preview. Prefer this over creating
`*_old`/`*_v2` copies in the first place: keep one current file and let releases hold history.

### 3. When the whole project is done: `finalize`

1. Make sure the last version was released (step 1) so the final build is current.
2. Run `tidy.py finalize` (no flags). It only **previews**: source files that will move to
   `final/source/` (git history moves with them), the build that will move to
   `final/release/`, and everything else that will go to the Recycle Bin/Trash.
3. Show the user that summary in a few lines and ask once to confirm, unless they already
   told you to finalize without asking.
4. Run `tidy.py finalize --apply`.

"Source" means: files tracked by git plus untracked files that are not ignored and not
scratch; in a folder without git, every file except scratch, dependency folders and build
output. If something important would be trashed, add a glob to `keep` in `.organizer.json`
and preview again.

## Per-project settings (optional): `.organizer.json` in the project root

```json
{
  "build": "dist",
  "test": "npm test",
  "keep_versions": 1,
  "releases_dir": "releases",
  "final_dir": "final",
  "keep": ["docs/**", "assets/*.psd"],
  "junk": ["*.prof", "playground/"]
}
```

Create it when you first release a project whose build folder or test command the script
cannot guess, so later runs need no flags.

## Rules

- Never permanently delete project files yourself (`rm -rf`, `Remove-Item`, `del`) to tidy
  up: use this script so everything lands in the Recycle Bin/Trash.
- Never release a version whose tests failed.
- If the script reports an error, read it and fix the cause (wrong `--build`, failing tests);
  do not work around its safety checks.
- Every trashed path is logged in `~/.organizer-ultra/trash-log.jsonl` if the user asks
  what was removed.
