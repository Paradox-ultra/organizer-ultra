import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("tidy", ROOT / "skills/organizer-ultra/scripts/tidy.py")
tidy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tidy)


def write(p: Path, text: str = "x") -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


class TidyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.proj = self.tmp / "proj"
        self.trash = self.tmp / "trash"
        self.proj.mkdir()
        os.environ["ORGANIZER_TRASH_DIR"] = str(self.trash)
        os.environ["ORGANIZER_HOME"] = str(self.tmp / "home")

    def tearDown(self):
        os.environ.pop("ORGANIZER_TRASH_DIR", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_tidy(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                code = tidy.main(["--project", str(self.proj), *args])
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def trashed(self):
        return sorted(p.name for p in self.trash.iterdir()) if self.trash.exists() else []

    def make_git_project(self):
        write(self.proj / "src/app.py", "print('hi')")
        write(self.proj / "README.md", "# proj")
        write(self.proj / ".gitignore", "dist/\nnode_modules/\n")
        git(self.proj, "init", "-q")
        git(self.proj, "add", ".")
        git(self.proj, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")

    # ---------------------------------------------------------------- release
    def test_release_requires_tests(self):
        write(self.proj / "dist/app.js")
        code, _ = self.run_tidy("release")
        self.assertEqual(code, 2)
        self.assertFalse((self.proj / "releases").exists())

    def test_release_refuses_when_tests_fail(self):
        write(self.proj / "dist/app.js")
        code, _ = self.run_tidy("release", "--test", f'"{sys.executable}" -c "import sys; sys.exit(1)"')
        self.assertEqual(code, 2)
        self.assertFalse((self.proj / "releases").exists())

    def test_release_keeps_latest_and_trashes_older(self):
        write(self.proj / "dist/app.js", "v1")
        ok = f'"{sys.executable}" -c "pass"'
        self.assertEqual(self.run_tidy("release", "--test", ok)[0], 0)
        self.assertTrue((self.proj / "releases/v1/app.js").exists())
        write(self.proj / "dist/app.js", "v2")
        self.assertEqual(self.run_tidy("release", "--tested")[0], 0)
        self.assertTrue((self.proj / "releases/v2/RELEASE.json").exists())
        self.assertFalse((self.proj / "releases/v1").exists())
        self.assertEqual(self.trashed(), ["v1"])
        self.assertEqual((self.proj / "releases/v2/app.js").read_text(), "v2")

    def test_release_named_version_and_keep(self):
        write(self.proj / "dist/a")
        for v in ("1.0.0", "1.1.0", "2.0.0"):
            self.assertEqual(self.run_tidy("release", "--tested", "--version", v, "--keep", "2")[0], 0)
        self.assertEqual(sorted(p.name for p in (self.proj / "releases").iterdir()), ["v1.1.0", "v2.0.0"])

    def test_release_source_snapshot(self):
        self.make_git_project()
        write(self.proj / "debug.log")
        self.assertEqual(self.run_tidy("release", "--tested", "--build", ".")[0], 0)
        self.assertTrue((self.proj / "releases/v1/src/app.py").exists())
        self.assertFalse((self.proj / "releases/v1/debug.log").exists())
        self.assertIn("/releases/", (self.proj / ".gitignore").read_text())

    # ---------------------------------------------------------------- clean
    def test_clean_trashes_scratch_but_not_tracked(self):
        self.make_git_project()
        write(self.proj / "server.log")
        write(self.proj / "src/__pycache__/app.cpython-312.pyc")
        write(self.proj / "src/report_v1.py")
        write(self.proj / "src/report_v2.py")
        write(self.proj / "src/app_old.py")
        write(self.proj / "keep.log")
        git(self.proj, "add", "-f", "keep.log")
        code, _ = self.run_tidy("clean")
        self.assertEqual(code, 0)
        self.assertEqual(self.trashed(), ["__pycache__", "app_old.py", "report_v1.py", "server.log"])
        self.assertTrue((self.proj / "src/report_v2.py").exists())
        self.assertTrue((self.proj / "keep.log").exists())  # tracked: never trashed
        self.assertTrue((self.proj / "src/app.py").exists())

    def test_clean_dry_run_moves_nothing(self):
        write(self.proj / "x.tmp")
        self.run_tidy("clean", "--dry-run")
        self.assertTrue((self.proj / "x.tmp").exists())
        self.assertEqual(self.trashed(), [])

    def test_clean_respects_keep(self):
        write(self.proj / ".organizer.json", json.dumps({"keep": ["important.log"]}))
        write(self.proj / "important.log")
        write(self.proj / "other.log")
        self.run_tidy("clean")
        self.assertTrue((self.proj / "important.log").exists())
        self.assertEqual(self.trashed(), ["other.log"])

    # ---------------------------------------------------------------- finalize
    def test_finalize_preview_changes_nothing(self):
        self.make_git_project()
        write(self.proj / "dist/app.js")
        code, out = self.run_tidy("finalize")
        self.assertEqual(code, 0)
        self.assertIn("Preview only", out)
        self.assertFalse((self.proj / "final").exists())

    def test_finalize_git_project(self):
        self.make_git_project()
        write(self.proj / "src/new_module.py")           # untracked source: kept
        write(self.proj / "dist/app.js", "old build")
        write(self.proj / "node_modules/x/index.js")
        write(self.proj / "notes.tmp")
        write(self.proj / "src/thing_old.py")
        self.assertEqual(self.run_tidy("release", "--tested")[0], 0)
        code, out = self.run_tidy("finalize", "--apply")
        self.assertEqual(code, 0, out)
        names = sorted(p.name for p in self.proj.iterdir())
        self.assertEqual(names, ["final"])
        s = self.proj / "final/source"
        self.assertTrue((s / "src/app.py").exists())
        self.assertTrue((s / "src/new_module.py").exists())
        self.assertTrue((s / "README.md").exists())
        self.assertTrue((s / ".git").is_dir())
        self.assertFalse((s / "src/thing_old.py").exists())
        self.assertTrue((self.proj / "final/release/app.js").exists())
        self.assertTrue((self.proj / "final/release/RELEASE.json").exists())
        # git history still works in the new location
        r = subprocess.run(["git", "-C", str(s), "status", "--porcelain"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        for t in ("node_modules", "notes.tmp", "dist"):
            self.assertIn(t, self.trashed())
        manifest = json.loads((self.proj / "final/FINAL.json").read_text())
        self.assertEqual(manifest["release_from"], "releases/v1")

    def test_finalize_without_git(self):
        write(self.proj / "main.py")
        write(self.proj / "lib/util.py")
        write(self.proj / "build/app.exe")
        write(self.proj / "temp/a.txt")
        write(self.proj / "run.log")
        code, out = self.run_tidy("finalize", "--apply")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.proj / "final/source/main.py").exists())
        self.assertTrue((self.proj / "final/source/lib/util.py").exists())
        self.assertTrue((self.proj / "final/release/app.exe").exists())
        self.assertFalse((self.proj / "final/source/run.log").exists())
        self.assertEqual(sorted(p.name for p in self.proj.iterdir()), ["final"])
        self.assertIn("temp", self.trashed())

    def test_finalize_refuses_existing_final(self):
        write(self.proj / "main.py")
        write(self.proj / "final/x")
        code, _ = self.run_tidy("finalize", "--apply", "--no-build")
        self.assertEqual(code, 1)

    def test_refuses_home(self):
        with self.assertRaises(SystemExit):
            tidy.main(["--project", str(Path.home()), "status"])


@unittest.skipUnless(sys.platform == "win32" and os.environ.get("ORGANIZER_REAL_TRASH") == "1",
                     "set ORGANIZER_REAL_TRASH=1 on Windows to test the real Recycle Bin")
class RealRecycleBinTest(unittest.TestCase):
    def test_sends_to_recycle_bin(self):
        os.environ.pop("ORGANIZER_TRASH_DIR", None)
        d = Path(tempfile.mkdtemp())
        f = write(d / "organizer-ultra-recycle-test.txt", "delete me")
        self.assertEqual(tidy.send_to_trash(f, d), "recycle-bin")
        self.assertFalse(f.exists())
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
