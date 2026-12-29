"""Run destructive interleavings only on disposable byte strings in child processes."""

import select
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

RACE = """
import sys
from pathlib import Path
from src.media_filesystem import move_without_replacing

source, target = map(Path, sys.argv[1:])
print("ready", flush=True)
if sys.stdin.readline():
    try:
        move_without_replacing(source, target)
    except FileExistsError:
        sys.exit(17)
"""

INTERRUPT = """
import errno, os, sys
from pathlib import Path
from src import media_filesystem as fs

source, target = map(Path, sys.argv[1:3])
native = fs._rename_exclusive

def publish(staged, destination):
    if staged == source:
        raise OSError(errno.EXDEV, "force staging")
    if sys.argv[3] == "before":
        os._exit(77)
    native(staged, destination)
    os._exit(78)

fs._rename_exclusive = publish
fs.move_without_replacing(source, target)
"""


class ProcessTests(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "select on child pipes requires POSIX")
    def test_four_processes_one_destination(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            target = root / "winner"
            children = {}
            for index in range(4):
                path = root / str(index)
                path.write_text(path.name)
                children[path] = stack.enter_context(subprocess.Popen(
                    [sys.executable, "-c", RACE, path, target], cwd=ROOT,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                ))
                stack.callback(children[path].kill)
            for child in children.values():
                self.assertTrue(select.select([child.stdout], [], [], 15)[0])
                self.assertEqual(child.stdout.readline(), "ready\n")
            for child in children.values():
                child.stdin.write("go\n")
                child.stdin.flush()
            results = {path: child.wait(timeout=15) for path, child in children.items()}
            self.assertCountEqual(results.values(), [0, 17, 17, 17])
            for path, code in results.items():
                self.assertEqual(path.exists(), code != 0)
                self.assertEqual((path if code else target).read_text(), path.name)

    def test_abrupt_exit_at_staging_boundaries(self):
        for phase, code in (("before", 77), ("after", 78)):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as tmp:
                source = Path(tmp) / "source.jpg"
                target = Path(tmp) / "destination.jpg"
                source.write_bytes(b"complete photo")
                result = subprocess.run(
                    [sys.executable, "-c", INTERRUPT, source, target, phase], cwd=ROOT, timeout=15, check=False,
                )
                self.assertEqual(result.returncode, code)
                self.assertEqual(source.read_bytes(), b"complete photo")
                self.assertEqual(target.exists(), phase == "after")
                if target.exists():
                    self.assertEqual(target.read_bytes(), source.read_bytes())
