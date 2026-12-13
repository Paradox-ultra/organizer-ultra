---
name: organize
description: Installs the user's starred GitHub repos as skills for every coding agent on this machine. Use when the user types "organize" or /organize, says they starred or saved a repo, asks to install/update/sync their starred skills, or asks which skills from their stars are installed. Also use when a task needs a capability you lack and the user may have starred a repo for it.
---

# organize

The user's GitHub **stars are their skill list**. Any starred repo that contains a
`SKILL.md` (the open Agent Skills format) is installed into every coding agent on this
machine: Claude Code (`~/.claude/skills`), Codex (`~/.codex/skills`), Gemini CLI
(`~/.gemini/skills`), Cursor (`~/.cursor/skills`), GitHub Copilot CLI (`~/.copilot/skills`),
OpenCode (`~/.config/opencode/skills`) and the shared `~/.agents/skills`.
Unstarring a repo removes the skills it installed. Changed repos are updated.

This already runs by itself (a Claude Code session-start hook plus a scheduled task every
30 minutes, set up by the installer). Run it by hand when the user asks, or right after
they say they starred something.

## Run it

```
python ~/.organizer-ultra/bin/organize.py
```

(`python3` on macOS/Linux; on Windows `~` is `%USERPROFILE%`. If that file is missing, run
`scripts/organize.py` from this skill's folder instead.) With no arguments it syncs.

Other commands:

| Command | What it does |
|---|---|
| `organize.py sync --force` | re-check every starred repo, even unchanged ones |
| `organize.py list` | skills organize has installed, and the repo each came from |
| `organize.py status` | GitHub login used, agents found, last sync, automation state |
| `organize.py automate` | turn automatic sync back on (`--off` to turn it off) |
| `organize.py uninstall` | remove every skill organize installed, and its automation |

## After running

- Tell the user in a line or two which skills were installed, updated or removed (the
  script prints this), and any repo that failed.
- Newly installed skills load in **new** agent sessions; if the current session cannot
  see one yet, say that a restart of the session picks it up. Until then you can read the
  new skill's `SKILL.md` directly from `~/.agents/skills/<name>/` and follow it.
- If it reports "no GitHub login found", ask the user to run `gh auth login` (or set
  `GITHUB_TOKEN`) and try again. Never ask for or type a token yourself.
- "Skipped (name taken)" means the user already has their own skill with that name;
  organize never overwrites skills it did not install. Mention it; do not delete theirs.

## Notes

- Repos are fetched with a shallow, sparse `git clone` of only their skill folders, so
  starring big repos is cheap. Repos without a `SKILL.md` are ignored.
- Starring a repo means trusting its instructions and scripts, like installing any
  extension. To skip one starred repo, add `"owner/repo"` to `"exclude"` in
  `~/.organizer-ultra/config.json`.
