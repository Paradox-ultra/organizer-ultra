#!/usr/bin/env python3
"""
organizer-ultra / tidy.py -- keep AI-built projects organized.

Commands
  release   after a version is built AND tested: snapshot it into releases/<version>/
            and send older versions to the Recycle Bin / Trash
  clean     send scratch files (logs, caches, temp files, *_old copies, superseded
            foo_v1.py when foo_v2.py exists...) to the Recycle Bin / Trash
  finalize  project done: move source code to final/source and the latest build to
            final/release, send everything else to the Recycle Bin / Trash
  status    show what organizer-ultra sees in this project

Safety rules (enforced by the code, not just documented):
  * Nothing is ever permanently deleted. Removed items go to the OS Recycle Bin / Trash.
  * Files tracked by git are never sent to the trash.
  * finalize only previews unless --apply is given.
  * release refuses to run unless tests pass (--test CMD) or you pass --tested.

Pure Python 3.8+ standard library. Works on Windows, macOS and Linux.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

VERSION = "1.0.0"
CONFIG_NAME = ".organizer.json"

DEFAULT_CONFIG = {
    "build": None,            # build output folder; auto-detected when null; "." = snapshot source
    "test": None,             # test command run before every release
    "releases_dir": "releases",
    "keep_versions": 1,       # how many releases to keep (older ones go to the trash)
    "final_dir": "final",
    "keep": [],               # globs that are always treated as source (never trashed)
    "junk": [],               # extra globs treated as scratch
}

BUILD_CANDIDATES = ["dist", "build", "out", "release", "publish", "bin", "target/release"]

JUNK_GLOBS = [
    "*.log", "*.tmp", "*.temp", "*.bak", "*.orig", "*.rej", "*.swp", "*.swo", "*~",
    "*.pyc", "*.pyo", ".DS_Store", "Thumbs.db", "desktop.ini",
    "npm-debug.log*", "yarn-debug.log*", "yarn-error.log*", "pnpm-debug.log*",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".hypothesis",
    ".parcel-cache", ".turbo", ".eslintcache", "coverage", ".coverage", "htmlcov", ".nyc_output",
    "tmp", "temp", "scratch", ".scratch",
]
# "old copy" naming that agents and people leave behind
STALE_GLOBS = [
    "*_old", "*_old.*", "*-old", "*-old.*", "*.old", "old_*", "*_backup*", "*-backup*",
    "* - Copy*", "* copy", "* copy.*", "*_copy", "*_copy.*", "*_unused*", "*_deprecated*",
]
# regenerable dependency folders: never part of "source", trashed by finalize
DEP_DIRS = ["node_modules", ".venv", "venv", ".tox", ".gradle", ".dart_tool", "Pods",
            ".next", ".nuxt", ".svelte-kit", ".angular", ".expo", "bower_components"]
ALWAYS_SKIP = {".git", ".hg", ".svn"}
VERSIONED_RE = re.compile(r"^(?P<stem>.+?)[ _.-]v(?P<n>\d+)(?P<ext>\.[A-Za-z0-9]+)?$", re.I)


# --------------------------------------------------------------------------- output
def say(msg: str = "") -> None:
    print(msg, flush=True)


def die(msg: str, code: int = 1) -> "None":
    print(f"organizer-ultra: error: {msg}", file=sys.stderr, flush=True)
    sys.exit(code)


# --------------------------------------------------------------------------- trash
class TrashError(RuntimeError):
    pass


def _unique(dest: Path) -> Path:
    if not dest.exists():
        return dest
    i = 1
    while True:
        cand = dest.with_name(f"{dest.name}.{i}")
        if not cand.exists():
            return cand
        i += 1


def _trash_windows(path: Path) -> None:
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE = 3
    FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO = 0x4, 0x10, 0x40
    FOF_NOERRORUI, FOF_WANTNUKEWARNING = 0x400, 0x4000
    buf = ctypes.create_unicode_buffer(str(path) + "\0")  # double NUL terminated
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = ctypes.cast(buf, wintypes.LPCWSTR)
    # FOF_WANTNUKEWARNING: if Windows cannot recycle (e.g. a drive with no Recycle Bin)
    # it asks instead of silently deleting forever.
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_WANTNUKEWARNING
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or op.fAnyOperationsAborted:
        raise TrashError(f"Windows refused to recycle {path} (code {rc:#x})")


def _trash_macos(path: Path) -> None:
    if Path("/usr/bin/trash").exists():  # macOS 14+ ships a native trash command
        r = subprocess.run(["/usr/bin/trash", str(path)], capture_output=True, text=True)
        if r.returncode == 0:
            return
    trash = Path.home() / ".Trash"
    trash.mkdir(exist_ok=True)
    shutil.move(str(path), str(_unique(trash / path.name)))


def _trash_linux(path: Path) -> None:
    if shutil.which("gio"):
        r = subprocess.run(["gio", "trash", str(path)], capture_output=True, text=True)
        if r.returncode == 0:
            return
    # freedesktop.org Trash spec
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "Trash"
    files, info = base / "files", base / "info"
    files.mkdir(parents=True, exist_ok=True)
    info.mkdir(parents=True, exist_ok=True)
    dest = _unique(files / path.name)
    from urllib.parse import quote
    stamp = _dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    (info / f"{dest.name}.trashinfo").write_text(
        f"[Trash Info]\nPath={quote(str(path.resolve()))}\nDeletionDate={stamp}\n", encoding="utf-8")
    shutil.move(str(path), str(dest))


def send_to_trash(path: Path, project: Path) -> str:
    """Move one file/folder to the OS trash. Returns the backend used."""
    path = Path(os.path.abspath(path))
    if not os.path.lexists(path):
        return "missing"
    override = os.environ.get("ORGANIZER_TRASH_DIR")  # tests / headless machines
    if override:
        d = Path(override)
        d.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(_unique(d / path.name)))
        backend = "dir:" + override
    elif sys.platform == "win32":
        _trash_windows(path)
        backend = "recycle-bin"
    elif sys.platform == "darwin":
        _trash_macos(path)
        backend = "trash"
    else:
        _trash_linux(path)
        backend = "trash"
    _log({"action": "trash", "project": str(project), "path": str(path), "backend": backend})
    return backend


def _log(entry: dict) -> None:
    try:
        d = Path(os.environ.get("ORGANIZER_HOME") or Path.home()) / ".organizer-ultra"
        d.mkdir(parents=True, exist_ok=True)
        entry = {"time": _dt.datetime.now().isoformat(timespec="seconds"), **entry}
        with open(d / "trash-log.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError:
        pass


# --------------------------------------------------------------------------- project helpers
def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def find_root(start: Path) -> Path:
    if shutil.which("git"):
        r = git(start, "rev-parse", "--show-toplevel")
        if r.returncode == 0 and r.stdout.strip():
            return Path(r.stdout.strip()).resolve()
    cur = start.resolve()
    for p in [cur, *cur.parents]:
        if (p / CONFIG_NAME).exists():
            return p
    return cur


def is_git(root: Path) -> bool:
    return (root / ".git").exists() and shutil.which("git") is not None


def tracked_files(root: Path) -> set[str]:
    if not is_git(root):
        return set()
    r = git(root, "ls-files", "-z")
    return {p for p in r.stdout.split("\0") if p} if r.returncode == 0 else set()


def untracked_unignored(root: Path) -> set[str]:
    if not is_git(root):
        return set()
    r = git(root, "ls-files", "-z", "--others", "--exclude-standard")
    return {p for p in r.stdout.split("\0") if p} if r.returncode == 0 else set()


def load_config(root: Path) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    f = root / CONFIG_NAME
    if f.exists():
        try:
            cfg.update(json.loads(f.read_text(encoding="utf-8")))
        except json.JSONDecodeError as e:
            die(f"{CONFIG_NAME} is not valid JSON: {e}")
    return cfg


def match_any(rel: str, globs: list[str]) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(name, g) or fnmatch.fnmatch(rel, g) for g in globs)


def rel(root: Path, p: Path) -> str:
    return p.relative_to(root).as_posix()


def detect_build(root: Path, cfg: dict) -> Path | None:
    if cfg.get("build"):
        return (root / cfg["build"]).resolve()
    for c in BUILD_CANDIDATES:
        p = root / c
        if p.is_dir() and any(p.iterdir()):
            return p.resolve()
    return None


def release_dirs(root: Path, cfg: dict) -> list[Path]:
    d = root / cfg["releases_dir"]
    if not d.is_dir():
        return []

    def created(p: Path) -> str:
        m = p / "RELEASE.json"
        if m.exists():
            try:
                return json.loads(m.read_text(encoding="utf-8")).get("created", "")
            except (OSError, json.JSONDecodeError):
                pass
        return _dt.datetime.fromtimestamp(p.stat().st_mtime).isoformat()

    return sorted((p for p in d.iterdir() if p.is_dir()), key=created)


def contains_tracked(relpath: str, tracked: set[str]) -> bool:
    prefix = relpath.rstrip("/") + "/"
    return relpath in tracked or any(t.startswith(prefix) for t in tracked)


def fmt_list(items: list[str], limit: int = 25) -> str:
    out = [f"    - {i}" for i in items[:limit]]
    if len(items) > limit:
        out.append(f"    ... and {len(items) - limit} more")
    return "\n".join(out) if out else "    (nothing)"


# --------------------------------------------------------------------------- scanning
def scan_scratch(root: Path, cfg: dict, include_deps: bool = False) -> list[Path]:
    """Scratch items safe to trash at any time. Never returns git-tracked files."""
    tracked = tracked_files(root)
    junk = JUNK_GLOBS + STALE_GLOBS + list(cfg.get("junk") or [])
    keep = list(cfg.get("keep") or [])
    protected = {cfg["releases_dir"], cfg["final_dir"]}
    build = detect_build(root, cfg)
    found: list[Path] = []

    for dirpath, dirnames, filenames in os.walk(root):
        d = Path(dirpath)
        drel = "" if d == root else rel(root, d)
        keep_dirs = []
        for name in sorted(dirnames):
            p = d / name
            r = f"{drel}/{name}" if drel else name
            if name in ALWAYS_SKIP or (not drel and name in protected) or (build and p.resolve() == build):
                continue
            if match_any(r, keep):
                continue
            if name in DEP_DIRS:
                if include_deps and not contains_tracked(r, tracked):
                    found.append(p)
                continue
            if match_any(r, junk) and not contains_tracked(r, tracked):
                found.append(p)
                continue
            keep_dirs.append(name)
        dirnames[:] = keep_dirs

        # superseded versioned copies: foo_v1.py when foo_v3.py exists
        families: dict[tuple[str, str], list[tuple[int, str]]] = {}
        for name in filenames:
            m = VERSIONED_RE.match(name)
            if m:
                key = (m.group("stem").lower(), (m.group("ext") or "").lower())
                families.setdefault(key, []).append((int(m.group("n")), name))
        superseded = set()
        for members in families.values():
            if len(members) > 1:
                members.sort()
                superseded.update(n for _, n in members[:-1])

        for name in sorted(filenames):
            r = f"{drel}/{name}" if drel else name
            if r in tracked or match_any(r, keep) or name == CONFIG_NAME:
                continue
            if match_any(r, junk) or name in superseded:
                found.append(d / name)
    return found


def source_files(root: Path, cfg: dict) -> list[str]:
    """Relative paths of the project's real source files."""
    protected = (cfg["releases_dir"], cfg["final_dir"])
    keep = list(cfg.get("keep") or [])
    scratch = {rel(root, p) for p in scan_scratch(root, cfg, include_deps=True)}

    def under_scratch(r: str) -> bool:
        parts = r.split("/")
        return any("/".join(parts[:i]) in scratch for i in range(1, len(parts) + 1))

    build = detect_build(root, cfg)
    build_rel = rel(root, build) if build and build != root and root in build.parents else None

    if is_git(root):
        tracked = tracked_files(root)
        cand = tracked | untracked_unignored(root)
        out = []
        for r in cand:
            if not (root / r).exists():
                continue
            if r in tracked or match_any(r, keep):
                out.append(r)
                continue
            if r.split("/")[0] in protected or under_scratch(r):
                continue
            if build_rel and (r == build_rel or r.startswith(build_rel + "/")):
                continue
            out.append(r)
        return sorted(set(out))

    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        d = Path(dirpath)
        drel = "" if d == root else rel(root, d)
        nd = []
        for n in dirnames:
            r = f"{drel}/{n}" if drel else n
            if n in ALWAYS_SKIP or n in DEP_DIRS or (not drel and n in protected):
                continue
            if build_rel and r == build_rel and not match_any(r, keep):
                continue
            if r in scratch and not match_any(r, keep):
                continue
            nd.append(n)
        dirnames[:] = nd
        for n in filenames:
            r = f"{drel}/{n}" if drel else n
            if r in scratch and not match_any(r, keep):
                continue
            out.append(r)
    return sorted(out)


# --------------------------------------------------------------------------- commands
def trash_all(items: list[Path], root: Path, dry: bool) -> int:
    n = 0
    for p in items:
        if dry:
            continue
        try:
            send_to_trash(p, root)
            n += 1
        except (TrashError, OSError) as e:
            say(f"  ! could not trash {p}: {e}")
    return n


def cmd_clean(a, root: Path, cfg: dict) -> int:
    items = scan_scratch(root, cfg, include_deps=a.deps)
    rels = [rel(root, p) + ("/" if p.is_dir() else "") for p in items]
    say(f"Scratch items in {root}: {len(items)}")
    say(fmt_list(rels))
    if not items:
        return 0
    if a.dry_run:
        say("\nDry run: nothing moved.")
        return 0
    n = trash_all(items, root, False)
    say(f"\nSent {n} item(s) to the {trash_name()}.")
    return 0


def next_version(root: Path, cfg: dict) -> str:
    best = 0
    for p in release_dirs(root, cfg):
        m = re.fullmatch(r"v(\d+)", p.name)
        if m:
            best = max(best, int(m.group(1)))
    return f"v{best + 1}"


def ensure_gitignored(root: Path, entry: str) -> None:
    if not is_git(root):
        return
    if git(root, "check-ignore", "-q", entry).returncode == 0:
        return
    gi = root / ".gitignore"
    text = gi.read_text(encoding="utf-8") if gi.exists() else ""
    if text and not text.endswith("\n"):
        text += "\n"
    gi.write_text(text + f"/{entry}/\n", encoding="utf-8")
    say(f"  added /{entry}/ to .gitignore")


def cmd_release(a, root: Path, cfg: dict) -> int:
    test_cmd = a.test or cfg.get("test")
    if test_cmd:
        say(f"Running tests: {test_cmd}")
        r = subprocess.run(test_cmd, shell=True, cwd=root)
        if r.returncode != 0:
            die(f"tests failed (exit {r.returncode}); nothing was moved. Fix and re-run.", 2)
        say("Tests passed.")
    elif not a.tested:
        die("refusing to release an untested version. Pass --test \"<cmd>\", set \"test\" in "
            f"{CONFIG_NAME}, or pass --tested after you ran the tests yourself.", 2)

    if a.build == "." or cfg.get("build") == ".":
        build = root
    else:
        build = (root / a.build).resolve() if a.build else detect_build(root, cfg)
    if build is None or not build.exists():
        die("no build output found (looked for " + ", ".join(BUILD_CANDIDATES) +
            "). Pass --build <folder>, or --build . for projects with no build step.")

    version = a.version or next_version(root, cfg)
    if not version.lower().startswith("v"):
        version = "v" + version
    rdir = root / cfg["releases_dir"]
    target = rdir / version
    older = [p for p in release_dirs(root, cfg) if p.resolve() != target.resolve()]
    keep_n = max(1, int(a.keep if a.keep is not None else cfg.get("keep_versions", 1)))
    to_trash = older[: max(0, len(older) - (keep_n - 1))]

    say(f"Release {version}: {rel(root, build) if build != root else 'source snapshot'} -> "
        f"{rel(root, target)}")
    say(f"Older versions to {trash_name()} (keeping {keep_n}):")
    say(fmt_list([rel(root, p) for p in to_trash]))
    if a.dry_run:
        say("\nDry run: nothing moved.")
        return 0

    if target.exists():
        if not a.force:
            die(f"{rel(root, target)} already exists. Use a new --version, or --force to replace it.")
        send_to_trash(target, root)
    rdir.mkdir(parents=True, exist_ok=True)

    if build == root:
        files = source_files(root, cfg)
        for r in files:
            dest = target / r
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / r, dest)
    else:
        shutil.copytree(build, target)

    commit = None
    if is_git(root):
        r = git(root, "rev-parse", "--short", "HEAD")
        commit = r.stdout.strip() if r.returncode == 0 else None
    (target / "RELEASE.json").write_text(json.dumps({
        "version": version,
        "created": _dt.datetime.now().isoformat(timespec="seconds"),
        "source": "source snapshot" if build == root else rel(root, build),
        "tests": test_cmd or "run by agent (--tested)",
        "git_commit": commit,
        "notes": a.notes,
    }, indent=2) + "\n", encoding="utf-8")
    ensure_gitignored(root, cfg["releases_dir"])

    n = trash_all(to_trash, root, False)
    say(f"\nReleased {version}. Sent {n} older version(s) to the {trash_name()}.")
    return 0


def cmd_finalize(a, root: Path, cfg: dict) -> int:
    final = (root / (a.dest or cfg["final_dir"])).resolve()
    if final.exists() and any(final.iterdir()) and not a.force:
        die(f"{final} already exists and is not empty (use --force to merge into it).")
    if final != root and root not in final.parents:
        die("--dest must be inside the project folder.")

    src = source_files(root, cfg)
    final_top = rel(root, final).split("/")[0]
    src = [s for s in src if s.split("/")[0] != final_top]

    releases = release_dirs(root, cfg)
    build = None
    if not a.no_build:
        if a.build:
            build = (root / a.build).resolve()
        elif releases:
            build = releases[-1]
        else:
            build = detect_build(root, cfg)
    if build is not None and not build.exists():
        die(f"build folder {build} does not exist")

    # everything at top level that is not the final folder will be gone afterwards
    leftovers = []
    src_top = {s.split("/")[0] for s in src}
    for child in sorted(root.iterdir()):
        if child.resolve() == final or child.name == ".git":
            continue
        leftovers.append(child)

    say(f"Finalize {root.name}")
    say(f"  source files -> {rel(root, final)}/source/  ({len(src)} files"
        + (", plus .git history" if (root / '.git').exists() else "") + ")")
    say(fmt_list(src, 15))
    say(f"  final build  -> {rel(root, final)}/release/  "
        + (f"(from {rel(root, build)})" if build else "(none found; pass --build to add one)"))
    src_set = set(src)
    build_top = rel(root, build).split("/")[0] if build else None
    trash_preview = []
    for c in leftovers:
        if c.name in src_set:
            continue  # a top-level source file: it moves, it is not trashed
        if c.is_dir() and (c.name in src_top or c.name == build_top):
            trash_preview.append(c.name + "/ (whatever is left after the moves)")
        else:
            trash_preview.append(c.name + ("/" if c.is_dir() else ""))
    say(f"  everything else -> {trash_name()}:")
    say(fmt_list(trash_preview, 30))

    if not a.apply:
        say("\nPreview only. Re-run with --apply to do it.")
        return 0

    sdir, rdir = final / "source", final / "release"
    sdir.mkdir(parents=True, exist_ok=True)
    for r in src:
        dest = sdir / r
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(root / r), str(dest))
    if (root / ".git").exists():
        shutil.move(str(root / ".git"), str(sdir / ".git"))
    if (root / CONFIG_NAME).exists() and not (sdir / CONFIG_NAME).exists():
        shutil.move(str(root / CONFIG_NAME), str(sdir / CONFIG_NAME))
    if build is not None:
        if rdir.exists():
            send_to_trash(rdir, root)
        shutil.move(str(build), str(rdir))

    # prune folders emptied by the moves, then trash whatever is left
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        d = Path(dirpath)
        if d == root or final == d or final in d.parents:
            continue
        try:
            d.rmdir()
        except OSError:
            pass
    trashed = []
    for child in sorted(root.iterdir()):
        if child.resolve() == final:
            continue
        try:
            send_to_trash(child, root)
            trashed.append(child.name)
        except (TrashError, OSError) as e:
            say(f"  ! could not trash {child}: {e}")

    (final / "FINAL.json").write_text(json.dumps({
        "project": root.name,
        "finalized": _dt.datetime.now().isoformat(timespec="seconds"),
        "source_files": len(src),
        "release_from": rel(root, build) if build else None,
        "sent_to_trash": trashed,
    }, indent=2) + "\n", encoding="utf-8")
    say(f"\nDone. Source: {sdir}\n      Release: {rdir if build else '(none)'}\n"
        f"      Sent {len(trashed)} top-level item(s) to the {trash_name()}.")
    return 0


def cmd_status(a, root: Path, cfg: dict) -> int:
    build = detect_build(root, cfg)
    rels = release_dirs(root, cfg)
    scratch = scan_scratch(root, cfg)
    say(f"organizer-ultra {VERSION}")
    say(f"  project   : {root}")
    say(f"  git       : {'yes' if is_git(root) else 'no'}")
    say(f"  config    : {CONFIG_NAME} {'found' if (root / CONFIG_NAME).exists() else 'not found (defaults)'}")
    say(f"  build dir : {rel(root, build) if build else 'not detected'}")
    say(f"  test cmd  : {cfg.get('test') or 'not set'}")
    say(f"  releases  : {', '.join(p.name for p in rels) or 'none'}")
    say(f"  scratch   : {len(scratch)} item(s) clean would trash")
    say(f"  trash     : {trash_name()}")
    return 0


def trash_name() -> str:
    if os.environ.get("ORGANIZER_TRASH_DIR"):
        return f"trash folder {os.environ['ORGANIZER_TRASH_DIR']}"
    return "Recycle Bin" if sys.platform == "win32" else "Trash"


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="tidy.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", default=".", help="project folder (default: current folder / git root)")
    ap.add_argument("--version", action="version", version=VERSION)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("release", help="snapshot a built+tested version, trash older versions")
    p.add_argument("--version", dest="version", help="version label, e.g. 1.2.0 (default: next vN)")
    p.add_argument("--build", help="build output folder (default: auto-detect; '.' = snapshot source)")
    p.add_argument("--test", help="test command that must pass first")
    p.add_argument("--tested", action="store_true", help="you already ran the tests and they passed")
    p.add_argument("--keep", type=int, help="number of versions to keep (default 1)")
    p.add_argument("--notes", help="short release notes")
    p.add_argument("--force", action="store_true", help="replace an existing release of that version")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("clean", help="trash scratch files, caches, old copies")
    p.add_argument("--deps", action="store_true", help="also trash dependency folders (node_modules, .venv...)")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("finalize", help="project done: keep source + final build, trash the rest")
    p.add_argument("--apply", action="store_true", help="actually do it (default is a preview)")
    p.add_argument("--build", help="folder holding the final build (default: latest release or build dir)")
    p.add_argument("--no-build", action="store_true", help="project has no build output")
    p.add_argument("--dest", help="final folder name inside the project (default: final)")
    p.add_argument("--force", action="store_true")

    sub.add_parser("status", help="show what organizer-ultra sees")

    a = ap.parse_args(argv)
    start = Path(a.project).resolve()
    if not start.is_dir():
        die(f"{start} is not a folder")
    root = find_root(start)
    if root == Path.home().resolve() or root.parent == root:
        die(f"refusing to organize {root}: point --project at a project folder.")
    cfg = load_config(root)
    return {"release": cmd_release, "clean": cmd_clean, "finalize": cmd_finalize,
            "status": cmd_status}[a.cmd](a, root, cfg)


if __name__ == "__main__":
    sys.exit(main())
