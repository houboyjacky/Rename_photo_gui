import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(sys.platform == "darwin", "macOS packaging tools")
class LocalReleaseTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "test repository"
        (self.repo / "scripts").mkdir(parents=True)
        (self.repo / "src").mkdir()
        self.script = self.repo / "scripts/release.sh"
        self.script.write_bytes((Path(__file__).resolve().parents[1] / "scripts/release.sh").read_bytes())
        self.script.chmod(0o755)
        self.version = self.repo / "src/version.py"
        self.version.write_text('__version__ = "1.0.0"\n')
        self.unrelated = self.repo / "unrelated.txt"
        self.unrelated.write_text("original\n")
        self.env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
        self.git("init", "-q")
        self.git("config", "user.name", "Release Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("add", ".")
        self.git("commit", "-qm", "Fixture")

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.repo), *args], env=self.env, text=True,
        ).strip()

    def run_fixture(self, build, version="1.0.1", tag="y"):
        script = self.repo / "scripts/build_macos.sh"
        script.write_text('#!/bin/bash\nset -eu\nroot="$(cd "$(dirname "$0")/.." && pwd)"\n' + build)
        script.chmod(0o755)
        return subprocess.run(
            [str(self.script)], cwd=self.root, env=self.env, input=f"{version}\n{tag}\n",
            text=True, capture_output=True,
        )

    @staticmethod
    def build_fixture():
        return (
            'app="$RENAME_MEDIA_DIST_DIR/RenameMedia.app"\n'
            'mkdir -p "$app/Contents/MacOS"\n'
            'cp /usr/bin/true "$app/Contents/MacOS/RenameMedia"\n'
            'cp "$root/src/version.py" "$app/Contents/version.py"\n'
        )

    def test_build_failure_keeps_original_version_and_does_not_tag(self):
        result = self.run_fixture("exit 42\n")
        self.assertEqual(result.returncode, 42)
        self.assertNotIn("Verified local archive", result.stdout)
        self.assertEqual(self.version.read_text(), '__version__ = "1.0.0"\n')
        self.assertEqual(self.git("tag", "--list"), "")

    def test_missing_archive_source_leaves_no_tag_or_version_change(self):
        result = self.run_fixture("exit 0\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list((self.repo / "dist").iterdir()), [])
        self.assertEqual(self.version.read_text(), '__version__ = "1.0.0"\n')
        self.assertEqual(self.git("tag", "--list"), "")

    def test_only_version_is_committed_after_verified_archive(self):
        self.unrelated.write_text("user's staged work\n")
        self.git("add", "unrelated.txt")
        result = self.run_fixture(self.build_fixture())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Verified local archive", result.stdout)
        self.assertEqual(self.git("tag", "--list"), "v1.0.1")
        self.assertEqual(self.git("show", "--format=", "--name-only", "v1.0.1"), "src/version.py")
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "unrelated.txt")
        self.assertEqual(self.git("show", "HEAD:unrelated.txt"), "original")
        self.assertEqual(len(list((self.repo / "dist").glob("*.zip"))), 1)

    def test_rejected_commit_keeps_existing_app_and_allows_retry(self):
        app = self.repo / "dist/RenameMedia.app"
        app.mkdir(parents=True)
        prior = app / "marker"
        prior.write_text("previous build")
        hook = self.repo / ".git/hooks/pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        self.assertNotEqual(self.run_fixture(self.build_fixture()).returncode, 0)
        self.assertEqual(prior.read_text(), "previous build")
        self.assertEqual(self.version.read_text(), '__version__ = "1.0.0"\n')
        self.assertEqual(self.git("tag", "--list"), "")
        self.assertEqual(list(app.parent.glob("*.zip")), [])
        hook.unlink()
        self.assertEqual(self.run_fixture(self.build_fixture()).returncode, 0)

    def test_existing_version_edit_is_preserved(self):
        self.version.write_text('__version__ = "1.0.0"\n# user edit\n')
        result = self.run_fixture("exit 0\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("# user edit", self.version.read_text())
        self.assertEqual(self.git("tag", "--list"), "")
