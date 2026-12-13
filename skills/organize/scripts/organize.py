#!/usr/bin/env python3
"""
organizer-ultra / organize.py -- turn your GitHub stars into skills for every coding agent.

Star a GitHub repo that contains a SKILL.md (Agent Skills format) and `organize` installs
those skills into every coding agent on this machine: Claude Code, Codex, Gemini CLI,
Cursor, GitHub Copilot CLI, OpenCode, and the shared ~/.agents/skills folder.
Unstar it and the skills it installed are removed again. Updated repos are re-synced.

Commands
  sync            sync starred repos -> skills (this is what `organize` runs)
  list            show the skills organize manages
  status          show config, agents found, last sync, automation
  setup           first-time setup (used by install.py): config, automation, first sync
  install-local   install skills from a local folder (offline / development)
  automate        (re)register the automatic triggers; --off removes them
  uninstall       remove every skill organize installed and the automation

Only skills organize installed itself (folders carrying a .organizer-ultra.json marker)
are ever replaced or removed. Your hand-made skills are never touched.

Pure Python 3.8+ standard library + git. Uses the GitHub CLI (gh) when it is logged in,
otherwise GITHUB_TOKEN / GH_TOKEN, otherwise the public API for your username.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

VERSION = "1.0.0"
SELF_REPO = "Paradox-ultra/organizer-ultra"
MARKER = ".organizer-ultra.json"
TAG = "organizer-ultra"
MAX_SKILLS_PER_REPO = 60
SKIP_DIR_PARTS = {"node_modules", ".git", "__tests__", "test", "tests", "fixtures",
                  "template", "templates", ".github"}


def home() -> Path:
    return Path(os.environ.get("ORGANIZER_HOME") or Path.home())


def state_dir() -> Path:
    return home() / ".organizer-ultra"


# (agent, folder whose presence means "installed", skills folder) relative to home
AGENTS = [
    ("Claude Code", ".claude", ".claude/skills"),
    ("Codex", ".codex", ".codex/skills"),
    ("Gemini CLI", ".gemini", ".gemini/skills"),
    ("Cursor", ".cursor", ".cursor/skills"),
    ("GitHub Copilot CLI", ".copilot", ".copilot/skills"),
    ("OpenCode", ".config/opencode", ".config/opencode/skills"),
    ("Shared (~/.agents)", None, ".agents/skills"),
]

QUIET = False


def say(msg: str = "") -> None:
    if not QUIET:
        print(msg, flush=True)


def warn(msg: str) -> None:
    print(f"organize: {msg}", file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- json files
def read_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def write_json(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def load_config() -> dict:
    cfg = {"github_user": None, "pinned": [SELF_REPO], "exclude": [], "extra_targets": [],
           "remove_unstarred": True}
    cfg.update(read_json(state_dir() / "config.json", {}))
    return cfg


def load_state() -> dict:
    s = read_json(state_dir() / "state.json", {})
    s.setdefault("repos", {})
    s.setdefault("installed", {})
    return s


# --------------------------------------------------------------------------- helpers
def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("encoding", "utf-8")
    kw.setdefault("errors", "replace")
    if sys.platform == "win32":
        kw.setdefault("creationflags", 0x08000000)  # CREATE_NO_WINDOW
    return subprocess.run(cmd, **kw)


def rmtree(p: Path) -> None:
    def onerror(func, path, _exc):
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError:
            pass
    if p.is_symlink() or p.is_file():
        p.unlink()
    elif p.exists():
        shutil.rmtree(p, onerror=onerror)


def targets(cfg: dict) -> list[tuple[str, Path]]:
    h = home()
    out = []
    for agent, marker, sub in AGENTS:
        if marker is None or (h / marker).is_dir():
            out.append((agent, h / sub))
    for extra in cfg.get("extra_targets") or []:
        out.append(("Custom", Path(os.path.expanduser(extra))))
    return out


def skill_name(skill_dir: Path, fallback: str) -> str:
    name = None
    try:
        text = (skill_dir / "SKILL.md").read_text(encoding="utf-8", errors="replace")
        m = re.match(r"^﻿?---\s*\n(.*?)\n---", text, re.S)
        if m:
            n = re.search(r"^name:\s*['\"]?([^'\"\n]+?)['\"]?\s*$", m.group(1), re.M)
            if n:
                name = n.group(1)
    except OSError:
        pass
    name = (name or fallback).strip().lower()
    name = re.sub(r"[^a-z0-9._-]+", "-", name).strip("-.") or "skill"
    return name[:64]


# --------------------------------------------------------------------------- GitHub access
_GH_OK = None


def gh_ok() -> bool:
    global _GH_OK
    if _GH_OK is None:
        _GH_OK = bool(shutil.which("gh")) and run(["gh", "auth", "status"]).returncode == 0
    return _GH_OK


def token() -> str | None:
    return os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")


def api(path: str):
    """GET an api.github.com path and return parsed JSON (None on 404)."""
    if gh_ok():
        r = run(["gh", "api", path])
        if r.returncode != 0:
            if "404" in r.stderr or "Not Found" in r.stderr:
                return None
            raise RuntimeError(r.stderr.strip() or f"gh api {path} failed")
        return json.loads(r.stdout or "null")
    req = urllib.request.Request("https://api.github.com/" + path.lstrip("/"),
                                 headers={"Accept": "application/vnd.github+json",
                                          "User-Agent": "organizer-ultra"})
    if token():
        req.add_header("Authorization", "Bearer " + token())
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise RuntimeError(f"GitHub API {e.code} for {path}: {e.reason}")


def detect_user() -> str | None:
    if gh_ok():
        r = run(["gh", "api", "user", "--jq", ".login"])
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    if token():
        try:
            return api("user")["login"]
        except Exception:
            pass
    r = run(["git", "config", "--global", "github.user"]) if shutil.which("git") else None
    if r and r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip()
    return None


def list_starred(cfg: dict) -> list[dict]:
    fields = ("full_name", "default_branch", "pushed_at", "archived", "private")
    repos = []
    if gh_ok():
        r = run(["gh", "api", "--paginate", "user/starred?per_page=100",
                 "--jq", ".[] | {" + ", ".join(fields) + "}"])
        if r.returncode != 0:
            raise RuntimeError("could not list stars via gh: " + r.stderr.strip())
        repos = [json.loads(line) for line in r.stdout.splitlines() if line.strip()]
    else:
        base = "user/starred" if token() else None
        if base is None:
            user = cfg.get("github_user")
            if not user:
                raise RuntimeError("no GitHub login found. Run `gh auth login`, set GITHUB_TOKEN, "
                                   "or run `organize.py setup --github-user <name>`.")
            base = f"users/{user}/starred"
        page = 1
        while True:
            batch = api(f"{base}?per_page=100&page={page}") or []
            repos += [{k: r.get(k) for k in fields} for r in batch]
            if len(batch) < 100:
                break
            page += 1
    return repos


def repo_info(full_name: str) -> dict | None:
    r = api(f"repos/{full_name}")
    if not r:
        return None
    return {k: r.get(k) for k in ("full_name", "default_branch", "pushed_at", "archived", "private")}


def find_skill_dirs(full_name: str, branch: str) -> list[str]:
    tree = api(f"repos/{full_name}/git/trees/{branch}?recursive=1")
    if not tree:
        return []
    dirs = []
    for t in tree.get("tree", []):
        if t.get("type") != "blob":
            continue
        path = t["path"]
        parts = path.split("/")
        if parts[-1] != "SKILL.md":
            continue
        if any(p.lower() in SKIP_DIR_PARTS for p in parts[:-1]):
            continue
        dirs.append("/".join(parts[:-1]))  # "" = repo root
    if tree.get("truncated"):
        warn(f"{full_name}: repository tree too large to scan fully; some skills may be missed")
    return sorted(dirs)[:MAX_SKILLS_PER_REPO]


def fetch_repo(full_name: str, dirs: list[str], dest: Path) -> str | None:
    """Shallow, sparse checkout of just the skill folders. Returns the commit sha."""
    rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    flags = ["--depth", "1", "--filter=blob:none", "--sparse", "--quiet",
             "-c", "core.longpaths=true"]
    if gh_ok():
        r = run(["gh", "repo", "clone", full_name, str(dest), "--", *flags])
    else:
        url = f"https://github.com/{full_name}.git"
        r = run(["git", "clone", *flags, url, str(dest)])
    if r.returncode != 0:
        raise RuntimeError(f"clone failed: {r.stderr.strip()[:300]}")
    if "" in dirs:
        r = run(["git", "-C", str(dest), "sparse-checkout", "disable"])
    else:
        r = run(["git", "-C", str(dest), "sparse-checkout", "set", "--no-cone",
                 *[f"/{d}/" for d in dirs]])
    if r.returncode != 0:
        raise RuntimeError(f"checkout failed: {r.stderr.strip()[:300]}")
    sha = run(["git", "-C", str(dest), "rev-parse", "HEAD"]).stdout.strip()
    return sha or None


# --------------------------------------------------------------------------- install / remove
def install_copy(src: Path, dest: Path, source: str, meta: dict) -> str:
    """Copy one skill folder into one agent's skills dir. Returns 'installed'|'updated'|'conflict'."""
    action = "installed"
    if dest.exists() or dest.is_symlink():
        marker = read_json(dest / MARKER, None)
        if not marker or marker.get("source") != source:
            return "conflict"
        rmtree(dest)
        action = "updated"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(".git", MARKER))
    write_json(dest / MARKER, {"source": source, "managed_by": "organizer-ultra",
                               "installed": _dt.datetime.now().isoformat(timespec="seconds"), **meta})
    return action


def remove_copy(dest: Path, source: str) -> bool:
    marker = read_json(dest / MARKER, None)
    if marker and marker.get("source") == source:
        rmtree(dest)
        return True
    return False


def install_skills_from(root: Path, rel_dirs: list[str], source: str, repo_label: str,
                        cfg: dict, state: dict, taken: dict, report: dict, meta: dict) -> list[str]:
    names = []
    seen_here: set[str] = set()
    # shallowest copy first: repos often ship the same skill once per agent (.claude/, .cursor/...)
    for d in sorted(rel_dirs, key=lambda x: (x.count("/"), x)):
        sdir = root / d if d else root
        if not (sdir / "SKILL.md").is_file():
            continue
        name = skill_name(sdir, (d.split("/")[-1] if d else repo_label.split("/")[-1]))
        if name in seen_here:
            continue
        seen_here.add(name)
        key = name
        if key in taken and taken[key] != f"{source}:{d}":
            key = f"{repo_label.split('/')[0].lower()}-{name}"
        prev = state["installed"].get(key)
        if prev and prev.get("source") != source:
            key = f"{repo_label.split('/')[0].lower()}-{name}"
        taken[key] = f"{source}:{d}"
        placed = []
        for agent, tdir in targets(cfg):
            res = install_copy(sdir, tdir / key, source, {"repo": repo_label, "path": d, **meta})
            if res == "conflict":
                report["conflicts"].append(f"{tdir / key} (exists and is not managed by organize)")
                continue
            placed.append(str(tdir / key))
        if placed:
            was = state["installed"].get(key)
            state["installed"][key] = {"source": source, "repo": repo_label, "path": d,
                                       "targets": placed, **meta}
            (report["updated"] if was else report["installed"]).append(key)
            names.append(key)
    return names


def refresh_self_binary(root: Path, rel_dirs: list[str]) -> None:
    for d in rel_dirs:
        cand = (root / d if d else root) / "scripts" / "organize.py"
        if cand.is_file():
            dest = state_dir() / "bin" / "organize.py"
            dest.parent.mkdir(parents=True, exist_ok=True)
            if cand.resolve() != dest.resolve():
                shutil.copy2(cand, dest)


# --------------------------------------------------------------------------- sync
class Lock:
    def __init__(self):
        self.path = state_dir() / "sync.lock"
        self.held = False

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists() and time.time() - self.path.stat().st_mtime < 900:
            return self
        self.path.write_text(str(os.getpid()), encoding="utf-8")
        self.held = True
        return self

    def __exit__(self, *exc):
        if self.held:
            try:
                self.path.unlink()
            except OSError:
                pass


def cmd_sync(a) -> int:
    cfg, state = load_config(), load_state()
    if a.if_stale and state.get("last_sync"):
        try:
            age = (_dt.datetime.now() - _dt.datetime.fromisoformat(state["last_sync"])).total_seconds()
            if age < a.if_stale * 60:
                say(f"Synced {int(age // 60)} min ago; skipping (--if-stale {a.if_stale}).")
                return 0
        except ValueError:
            pass
    if not shutil.which("git"):
        warn("git is required for sync")
        return 1
    with Lock() as lock:
        if not lock.held:
            say("Another organize sync is already running.")
            return 0
        return _sync(cfg, state, a)


def _sync(cfg: dict, state: dict, a) -> int:
    report = {"installed": [], "updated": [], "removed": [], "conflicts": [], "errors": []}
    try:
        starred = list_starred(cfg)
    except Exception as e:  # network / auth: keep what is installed, report, retry next time
        warn(f"could not read your GitHub stars: {e}")
        return 1
    wanted = {r["full_name"]: r for r in starred}
    for pin in cfg.get("pinned") or []:
        if pin not in wanted:
            try:
                info = repo_info(pin)
                if info:
                    wanted[pin] = info
            except Exception as e:
                report["errors"].append(f"{pin}: {e}")
    for ex in cfg.get("exclude") or []:
        wanted.pop(ex, None)

    say(f"Checking {len(wanted)} repo(s) ({len(starred)} starred) for skills...")
    taken: dict = {k: f"{v['source']}:{v.get('path', '')}" for k, v in state["installed"].items()}
    repos_state = state["repos"]
    live_keys: set[str] = set()

    changed = []
    for full, info in sorted(wanted.items()):
        cached = repos_state.get(full)
        if cached and cached.get("pushed_at") == info.get("pushed_at") and not a.force:
            live_keys.update(cached.get("skills", []))
        else:
            changed.append((full, info))

    def prepare(item):
        """Network part, run in parallel: scan for skills, sparse-clone the ones that have some."""
        full, info = item
        dirs = find_skill_dirs(full, info.get("default_branch") or "HEAD")
        if not dirs:
            return dirs, None, None
        checkout = state_dir() / "repos" / full.replace("/", "__")
        return dirs, checkout, fetch_repo(full, dirs, checkout)

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {item[0]: pool.submit(prepare, item) for item in changed}

    for full, info in changed:
        source = f"github:{full}"
        cached = repos_state.get(full)
        try:
            dirs, checkout, sha = futures[full].result()
            if not dirs:
                repos_state[full] = {"pushed_at": info.get("pushed_at"), "skills": []}
                for old in (cached or {}).get("skills", []):
                    _remove_key(old, state, report)
                continue
            names = install_skills_from(checkout, dirs, source, full, cfg, state, taken, report,
                                        {"commit": sha})
            if full == SELF_REPO:
                refresh_self_binary(checkout, dirs)
            # skills that vanished from this repo
            for old in (cached or {}).get("skills", []):
                if old not in names:
                    _remove_key(old, state, report)
            repos_state[full] = {"pushed_at": info.get("pushed_at"), "skills": names, "commit": sha}
            live_keys.update(names)
            rmtree(checkout)
            say(f"  {full}: {len(names)} skill(s)")
        except Exception as e:
            report["errors"].append(f"{full}: {e}")
            if cached:
                live_keys.update(cached.get("skills", []))
            rmtree(state_dir() / "repos" / full.replace("/", "__"))

    # repos no longer starred
    for full in list(repos_state):
        if full not in wanted:
            if cfg.get("remove_unstarred", True):
                for key in repos_state[full].get("skills", []):
                    _remove_key(key, state, report)
            del repos_state[full]

    state["last_sync"] = _dt.datetime.now().isoformat(timespec="seconds")
    write_json(state_dir() / "state.json", state)
    _print_report(report)
    return 0 if not report["errors"] else 3


def _remove_key(key: str, state: dict, report: dict) -> None:
    entry = state["installed"].pop(key, None)
    if not entry:
        return
    for t in entry.get("targets", []):
        remove_copy(Path(t), entry["source"])
    report["removed"].append(key)


def _print_report(report: dict) -> None:
    for label in ("installed", "updated", "removed"):
        if report[label]:
            say(f"{label.capitalize()}: {', '.join(sorted(report[label]))}")
    for c in report["conflicts"]:
        say(f"Skipped (name taken): {c}")
    for e in report["errors"]:
        warn(e)
    if not any(report[k] for k in ("installed", "updated", "removed")):
        say("Everything is up to date.")
    else:
        say("New or changed skills are available in new agent sessions "
            "(restart a running session if it does not see them).")


# --------------------------------------------------------------------------- other commands
def cmd_install_local(a) -> int:
    cfg, state = load_config(), load_state()
    root = Path(a.folder).resolve()
    dirs = []
    for p in root.rglob("SKILL.md"):
        relp = p.parent.relative_to(root).as_posix()
        relp = "" if relp == "." else relp
        if not any(x.lower() in SKIP_DIR_PARTS for x in relp.split("/") if x):
            dirs.append(relp)
    if not dirs:
        warn(f"no SKILL.md found under {root}")
        return 1
    source = a.source or f"local:{root}"
    report = {"installed": [], "updated": [], "removed": [], "conflicts": [], "errors": []}
    taken = {k: f"{v['source']}:{v.get('path', '')}" for k, v in state["installed"].items()}
    label = a.source[len("github:"):] if a.source and a.source.startswith("github:") else root.name
    names = install_skills_from(root, sorted(dirs), source, label, cfg, state, taken, report, {})
    if label == SELF_REPO:
        refresh_self_binary(root, sorted(dirs))
    if a.source and a.source.startswith("github:"):
        state["repos"].setdefault(label, {"pushed_at": None, "skills": []})
        state["repos"][label]["skills"] = names
    write_json(state_dir() / "state.json", state)
    _print_report(report)
    return 0


def cmd_list(a) -> int:
    state = load_state()
    if not state["installed"]:
        say("organize has not installed any skills yet. Star a repo that has a SKILL.md, then run sync.")
        return 0
    for key, e in sorted(state["installed"].items()):
        say(f"{key:32} {e.get('repo', e['source'])}{'/' + e['path'] if e.get('path') else ''}")
    return 0


def cmd_status(a) -> int:
    cfg, state = load_config(), load_state()
    say(f"organize {VERSION}")
    say(f"  GitHub     : {'gh CLI (logged in)' if gh_ok() else ('token' if token() else 'public API as ' + str(cfg.get('github_user')))}")
    say(f"  pinned     : {', '.join(cfg.get('pinned') or []) or 'none'}")
    say(f"  last sync  : {state.get('last_sync') or 'never'}")
    say(f"  skills     : {len(state['installed'])} managed")
    say("  agents     :")
    for agent, t in targets(cfg):
        say(f"    {agent:20} {t}")
    auto = automation_status()
    say(f"  automation : {auto}")
    return 0


# --------------------------------------------------------------------------- automation
def python_cmd(gui: bool = False) -> str:
    exe = Path(sys.executable)
    if gui and sys.platform == "win32":
        w = exe.with_name("pythonw.exe")
        if w.exists():
            exe = w
    return str(exe)


def bin_script() -> Path:
    return state_dir() / "bin" / "organize.py"


def ensure_bin() -> None:
    me = Path(__file__).resolve()
    dest = bin_script()
    dest.parent.mkdir(parents=True, exist_ok=True)
    if me != dest.resolve():
        shutil.copy2(me, dest)


def _claude_settings() -> Path:
    return home() / ".claude" / "settings.json"


def hook_install() -> str:
    if not (home() / ".claude").is_dir():
        return "Claude Code not found; no session hook"
    sp = _claude_settings()
    settings = read_json(sp, {}) if sp.exists() else {}
    if sp.exists() and not isinstance(settings, dict):
        return "could not parse ~/.claude/settings.json; hook not added"
    if sp.exists():
        shutil.copy2(sp, sp.with_name("settings.json.organizer-backup"))
    hooks = settings.setdefault("hooks", {})
    groups = [g for g in hooks.get("SessionStart", []) if TAG not in json.dumps(g)]
    cmd = f'"{python_cmd()}" "{bin_script()}" sync --background --if-stale 10 --quiet'
    # the command contains ~/.organizer-ultra/bin/..., which is how hook_remove finds it again
    groups.append({"hooks": [{"type": "command", "command": cmd, "timeout": 15}]})
    hooks["SessionStart"] = groups
    write_json(sp, settings)
    return "Claude Code SessionStart hook added"


def hook_remove() -> None:
    sp = _claude_settings()
    if not sp.exists():
        return
    settings = read_json(sp, None)
    if not isinstance(settings, dict) or "hooks" not in settings:
        return
    ss = settings["hooks"].get("SessionStart", [])
    new = [g for g in ss if TAG not in json.dumps(g)]
    if len(new) != len(ss):
        if new:
            settings["hooks"]["SessionStart"] = new
        else:
            settings["hooks"].pop("SessionStart", None)
        if not settings["hooks"]:
            settings.pop("hooks")
        write_json(sp, settings)


TASK_NAME = "organizer-ultra star sync"


def schedule_install(minutes: int) -> str:
    if sys.platform == "win32":
        tr = f'"{python_cmd(gui=True)}" "{bin_script()}" sync --quiet'
        r = run(["schtasks", "/Create", "/F", "/SC", "MINUTE", "/MO", str(minutes),
                 "/TN", TASK_NAME, "/TR", tr])
        return (f"Windows scheduled task every {minutes} min" if r.returncode == 0
                else f"scheduled task failed: {r.stderr.strip() or r.stdout.strip()}")
    if not shutil.which("crontab"):
        return "crontab not available; no schedule (the session hook and `organize` still work)"
    cur = run(["crontab", "-l"])
    lines = [l for l in (cur.stdout.splitlines() if cur.returncode == 0 else []) if TAG not in l]
    lines.append(f'*/{minutes} * * * * "{python_cmd()}" "{bin_script()}" sync --quiet >/dev/null 2>&1 # {TAG}')
    r = run(["crontab", "-"], input="\n".join(lines) + "\n")
    return f"cron job every {minutes} min" if r.returncode == 0 else f"cron failed: {r.stderr.strip()}"


def schedule_remove() -> None:
    if sys.platform == "win32":
        run(["schtasks", "/Delete", "/F", "/TN", TASK_NAME])
    elif shutil.which("crontab"):
        cur = run(["crontab", "-l"])
        if cur.returncode == 0 and TAG in cur.stdout:
            lines = [l for l in cur.stdout.splitlines() if TAG not in l]
            run(["crontab", "-"], input="\n".join(lines) + "\n" if lines else "")


def automation_status() -> str:
    parts = []
    sp = _claude_settings()
    if sp.exists() and TAG in sp.read_text(encoding="utf-8", errors="replace"):
        parts.append("Claude Code session hook")
    if sys.platform == "win32":
        if run(["schtasks", "/Query", "/TN", TASK_NAME]).returncode == 0:
            parts.append("Windows scheduled task")
    elif shutil.which("crontab"):
        cur = run(["crontab", "-l"])
        if cur.returncode == 0 and TAG in cur.stdout:
            parts.append("cron job")
    return ", ".join(parts) or "none (run `organize.py automate`)"


def cmd_automate(a) -> int:
    if a.off:
        hook_remove()
        schedule_remove()
        say("Automatic sync turned off.")
        return 0
    ensure_bin()
    if not a.no_hook:
        say("  " + hook_install())
    if not a.no_schedule:
        say("  " + schedule_install(a.every))
    return 0


def cmd_setup(a) -> int:
    cfg = load_config()
    user = a.github_user or cfg.get("github_user") or detect_user()
    cfg["github_user"] = user
    write_json(state_dir() / "config.json", cfg)
    ensure_bin()
    say(f"organizer-ultra setup (GitHub user: {user or 'unknown'})")
    if a.local:
        say("Installing bundled skills...")
        cmd_install_local(argparse.Namespace(folder=a.local, source=f"github:{SELF_REPO}"))
    if not a.no_auto:
        say("Turning on automatic sync:")
        cmd_automate(argparse.Namespace(off=False, no_hook=False, no_schedule=False, every=a.every))
    if a.no_sync:
        return 0
    say("Syncing your starred repos...")
    if not user and not gh_ok() and not token():
        warn("no GitHub account found; run `gh auth login` (or pass --github-user) and then `organize`.")
        return 0
    return cmd_sync(argparse.Namespace(if_stale=0, force=False))


def cmd_uninstall(a) -> int:
    state = load_state()
    report = {"removed": []}
    for key in list(state["installed"]):
        _remove_key(key, state, report)
    hook_remove()
    schedule_remove()
    rmtree(state_dir())
    say(f"Removed {len(report['removed'])} skill(s), the automation and ~/.organizer-ultra.")
    return 0


def spawn_background(argv: list[str]) -> int:
    log = state_dir() / "sync.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    args = [python_cmd(gui=True), str(Path(__file__).resolve())] + [x for x in argv if x != "--background"]
    fh = open(log, "a", encoding="utf-8")
    kw = {"stdout": fh, "stderr": fh, "stdin": subprocess.DEVNULL, "close_fds": True}
    if sys.platform == "win32":
        kw["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED|NEW_GROUP|NO_WINDOW
    else:
        kw["start_new_session"] = True
    subprocess.Popen(args, **kw)
    return 0


def main(argv: list[str] | None = None) -> int:
    global QUIET
    argv = list(sys.argv[1:] if argv is None else argv)
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="organize", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=VERSION)
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("sync", help="install/update/remove skills from your starred repos")
    p.add_argument("--if-stale", type=int, default=0, metavar="MIN", help="skip if synced in the last MIN minutes")
    p.add_argument("--force", action="store_true", help="re-check every repo even if unchanged")
    p.add_argument("--background", action="store_true", help="run detached and return immediately")
    p.add_argument("--quiet", action="store_true")

    sub.add_parser("list", help="list managed skills")
    sub.add_parser("status", help="show configuration and automation")

    p = sub.add_parser("setup", help="first-time setup")
    p.add_argument("--github-user")
    p.add_argument("--local", help="folder of a local organizer-ultra checkout to install from first")
    p.add_argument("--no-auto", action="store_true", help="do not register hook / scheduled task")
    p.add_argument("--no-sync", action="store_true")
    p.add_argument("--every", type=int, default=30, help="scheduled sync interval in minutes")

    p = sub.add_parser("install-local", help="install skills from a local folder")
    p.add_argument("folder")
    p.add_argument("--source", help=argparse.SUPPRESS)

    p = sub.add_parser("automate", help="register automatic sync (hook + scheduled task)")
    p.add_argument("--off", action="store_true")
    p.add_argument("--no-hook", action="store_true")
    p.add_argument("--no-schedule", action="store_true")
    p.add_argument("--every", type=int, default=30)

    sub.add_parser("uninstall", help="remove everything organize installed")

    a = ap.parse_args(argv)
    if a.cmd is None:  # bare `organize` == sync
        a = ap.parse_args(["sync"])
    QUIET = bool(getattr(a, "quiet", False))
    if a.cmd == "sync" and a.background:
        return spawn_background(argv)
    return {"sync": cmd_sync, "list": cmd_list, "status": cmd_status, "setup": cmd_setup,
            "install-local": cmd_install_local, "automate": cmd_automate,
            "uninstall": cmd_uninstall}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
