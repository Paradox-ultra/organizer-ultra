import argparse
import contextlib
import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("organize", ROOT / "skills/organize/scripts/organize.py")
org = importlib.util.module_from_spec(spec)
spec.loader.exec_module(org)


def write(p: Path, text: str = "x") -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def skill(folder: Path, name: str, body: str = "body") -> None:
    write(folder / "SKILL.md", f"---\nname: {name}\ndescription: test skill\n---\n{body}\n")


class FakeGitHub:
    """Repos live in local folders; stars are a dict we edit in the tests."""

    def __init__(self, base: Path):
        self.base = base
        self.stars = {}   # full_name -> pushed_at

    def repo(self, full):
        return self.base / full.replace("/", "__")

    def list_starred(self, cfg):
        return [{"full_name": f, "default_branch": "main", "pushed_at": p} for f, p in self.stars.items()]

    def repo_info(self, full):
        return {"full_name": full, "default_branch": "main", "pushed_at": "pinned-1"} if self.repo(full).exists() else None

    def find_skill_dirs(self, full, branch):
        root = self.repo(full)
        out = []
        for p in root.rglob("SKILL.md"):
            r = p.parent.relative_to(root).as_posix()
            out.append("" if r == "." else r)
        return sorted(out)

    def fetch_repo(self, full, dirs, dest):
        org.rmtree(dest)
        shutil.copytree(self.repo(full), dest)
        return "deadbeef"


class OrganizeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / "home"
        (self.home / ".claude").mkdir(parents=True)
        (self.home / ".codex").mkdir(parents=True)
        os.environ["ORGANIZER_HOME"] = str(self.home)
        self.gh = FakeGitHub(self.tmp / "github")
        self._saved = {}
        for name in ("list_starred", "repo_info", "find_skill_dirs", "fetch_repo"):
            self._saved[name] = getattr(org, name)
            setattr(org, name, getattr(self.gh, name))
        org.write_json(self.home / ".organizer-ultra/config.json", {"pinned": [], "github_user": "me"})
        org.QUIET = True

    def tearDown(self):
        for k, v in self._saved.items():
            setattr(org, k, v)
        os.environ.pop("ORGANIZER_HOME", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def sync(self, force=False):
        with contextlib.redirect_stdout(io.StringIO()):
            return org.cmd_sync(argparse.Namespace(if_stale=0, force=force))

    def installed(self, agent_dir=".claude/skills"):
        d = self.home / agent_dir
        return sorted(p.name for p in d.iterdir()) if d.exists() else []

    def test_star_installs_into_every_agent(self):
        skill(self.gh.repo("alice/tools") / "skills/pdf-magic", "pdf-magic")
        skill(self.gh.repo("alice/tools") / "skills/csv", "csv-wizard")
        write(self.gh.repo("alice/tools") / "skills/csv/scripts/run.py", "print(1)")
        self.gh.stars["alice/tools"] = "t1"
        self.assertEqual(self.sync(), 0)
        for agent in (".claude/skills", ".codex/skills", ".agents/skills"):
            self.assertEqual(self.installed(agent), ["csv-wizard", "pdf-magic"])
        # agents that are not installed get nothing
        self.assertFalse((self.home / ".gemini").exists())
        self.assertTrue((self.home / ".claude/skills/csv-wizard/scripts/run.py").exists())
        marker = json.loads((self.home / ".claude/skills/csv-wizard/.organizer-ultra.json").read_text())
        self.assertEqual(marker["source"], "github:alice/tools")

    def test_repo_without_skills_is_ignored(self):
        write(self.gh.repo("bob/lib") / "README.md")
        self.gh.stars["bob/lib"] = "t1"
        self.assertEqual(self.sync(), 0)
        self.assertEqual(self.installed(), [])

    def test_root_level_skill_uses_frontmatter_name(self):
        skill(self.gh.repo("carol/one-skill"), "Fancy Formatter")
        self.gh.stars["carol/one-skill"] = "t1"
        self.sync()
        self.assertEqual(self.installed(), ["fancy-formatter"])

    def test_unstar_removes(self):
        skill(self.gh.repo("alice/tools") / "s", "s1")
        self.gh.stars["alice/tools"] = "t1"
        self.sync()
        self.assertEqual(self.installed(), ["s1"])
        del self.gh.stars["alice/tools"]
        self.sync()
        self.assertEqual(self.installed(), [])
        self.assertEqual(self.installed(".agents/skills"), [])

    def test_update_when_repo_changes(self):
        skill(self.gh.repo("alice/tools") / "s", "s1", "version one")
        self.gh.stars["alice/tools"] = "t1"
        self.sync()
        skill(self.gh.repo("alice/tools") / "s", "s1", "version two")
        skill(self.gh.repo("alice/tools") / "t", "s2")
        self.sync()  # pushed_at unchanged -> cached, no work
        self.assertIn("version one", (self.home / ".claude/skills/s1/SKILL.md").read_text())
        self.gh.stars["alice/tools"] = "t2"
        self.sync()
        self.assertIn("version two", (self.home / ".claude/skills/s1/SKILL.md").read_text())
        self.assertEqual(self.installed(), ["s1", "s2"])
        # a skill deleted upstream is removed locally
        shutil.rmtree(self.gh.repo("alice/tools") / "t")
        self.gh.stars["alice/tools"] = "t3"
        self.sync()
        self.assertEqual(self.installed(), ["s1"])

    def test_never_overwrites_user_skill(self):
        write(self.home / ".claude/skills/mine/SKILL.md", "my own")
        skill(self.gh.repo("eve/x") / "mine", "mine")
        self.gh.stars["eve/x"] = "t1"
        self.sync()
        self.assertEqual((self.home / ".claude/skills/mine/SKILL.md").read_text(), "my own")
        self.assertTrue((self.home / ".codex/skills/mine/SKILL.md").exists())  # free elsewhere
        del self.gh.stars["eve/x"]
        self.sync()
        self.assertEqual((self.home / ".claude/skills/mine/SKILL.md").read_text(), "my own")
        self.assertFalse((self.home / ".codex/skills/mine").exists())

    def test_name_clash_between_repos(self):
        skill(self.gh.repo("alice/a") / "x", "helper")
        skill(self.gh.repo("bob/b") / "x", "helper")
        self.gh.stars.update({"alice/a": "t1", "bob/b": "t1"})
        self.sync()
        self.assertEqual(self.installed(), ["bob-helper", "helper"])

    def test_same_skill_shipped_per_agent_installs_once(self):
        r = self.gh.repo("mem/x")
        skill(r / "skills/forget", "forget", "canonical")
        skill(r / "integrations/.claude/skills/forget", "forget", "copy a")
        skill(r / "integrations/.cursor/skills/forget", "forget", "copy b")
        self.gh.stars["mem/x"] = "t1"
        self.sync()
        self.assertEqual(self.installed(), ["forget"])
        self.assertIn("canonical", (self.home / ".claude/skills/forget/SKILL.md").read_text())

    def test_pinned_and_excluded(self):
        skill(self.gh.repo("me/pinned") / "p", "pinned-skill")
        skill(self.gh.repo("spam/repo") / "q", "spammy")
        self.gh.stars["spam/repo"] = "t1"
        org.write_json(self.home / ".organizer-ultra/config.json",
                       {"pinned": ["me/pinned"], "exclude": ["spam/repo"]})
        self.sync()
        self.assertEqual(self.installed(), ["pinned-skill"])

    def test_if_stale_skips(self):
        skill(self.gh.repo("alice/tools") / "s", "s1")
        self.gh.stars["alice/tools"] = "t1"
        self.sync()
        shutil.rmtree(self.home / ".claude/skills/s1")
        with contextlib.redirect_stdout(io.StringIO()):
            org.cmd_sync(argparse.Namespace(if_stale=10, force=False))
        self.assertEqual(self.installed(), [])  # skipped: synced recently

    def test_install_local_this_repo(self):
        with contextlib.redirect_stdout(io.StringIO()):
            org.cmd_install_local(argparse.Namespace(folder=str(ROOT), source=f"github:{org.SELF_REPO}"))
        self.assertEqual(self.installed(), ["organize", "organizer-ultra"])
        self.assertTrue((self.home / ".organizer-ultra/bin/organize.py").exists())

    def test_hook_install_and_remove_keeps_other_settings(self):
        sp = self.home / ".claude/settings.json"
        org.write_json(sp, {"model": "x", "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "echo hi"}]}]}})
        org.hook_install()
        org.hook_install()  # idempotent
        s = json.loads(sp.read_text())
        self.assertEqual(len(s["hooks"]["SessionStart"]), 2)
        self.assertIn("--if-stale", json.dumps(s))
        org.hook_remove()
        s = json.loads(sp.read_text())
        self.assertEqual(s, {"model": "x", "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "echo hi"}]}]}})


if __name__ == "__main__":
    unittest.main()
