import errno
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import media_filesystem


class MediaFilesystemTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source.jpg"
        self.source.write_bytes(b"source photo")
        self.target = self.root / "target.jpg"

    def test_existing_destination_is_preserved(self):
        self.target.write_bytes(b"older photo")
        with self.assertRaises(FileExistsError):
            media_filesystem.move_without_replacing(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b"older photo")
        self.assertEqual(self.source.read_bytes(), b"source photo")

    def test_cross_volume_copy_is_published_before_removing_source(self):
        real_rename = media_filesystem._rename_exclusive

        def rename(source, target):
            if source == self.source:
                raise OSError(errno.EXDEV, "cross volume")
            self.assertTrue(self.source.exists())
            self.assertEqual(source.read_bytes(), b"source photo")
            real_rename(source, target)

        with patch.object(media_filesystem, "_rename_exclusive", side_effect=rename):
            media_filesystem.move_without_replacing(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b"source photo")
        self.assertEqual(list(self.root.iterdir()), [self.target])

    def test_cross_volume_copy_failure_keeps_source_and_removes_staging(self):
        def fail_copy(source, target, **kwargs):
            target.write_bytes(b"partial")
            raise OSError("simulated copy failure")

        with (
            patch.object(media_filesystem, "_rename_exclusive", side_effect=OSError(errno.EXDEV, "cross volume")),
            patch.object(media_filesystem, "_copy_exclusive", side_effect=fail_copy),
            self.assertRaisesRegex(OSError, "simulated copy failure"),
        ):
            media_filesystem.move_without_replacing(self.source, self.target)
        self.assertEqual(list(self.root.iterdir()), [self.source])
        self.assertEqual(self.source.read_bytes(), b"source photo")

    @unittest.skipIf(sys.platform == "win32", "Requires Unix file change times")
    def test_cross_volume_move_keeps_edits_that_preserve_size_and_mtime(self):
        original = self.source.stat()
        native_rename = media_filesystem._rename_exclusive
        native_copy = media_filesystem._copy_exclusive

        for edit_before_publish in (True, False):
            with self.subTest(edit_before_publish=edit_before_publish):
                self.source.write_bytes(b"source photo")
                os.utime(self.source, ns=(original.st_atime_ns, original.st_mtime_ns))

                def edit_source():
                    self.source.write_bytes(b"edited photo")
                    os.utime(self.source, ns=(original.st_atime_ns, original.st_mtime_ns))

                def rename(source, target, edit_before_publish=edit_before_publish):
                    if source == self.source:
                        raise OSError(errno.EXDEV, "cross volume")
                    native_rename(source, target)
                    if not edit_before_publish:
                        edit_source()

                def copy(source, target, edit_before_publish=edit_before_publish):
                    copied = native_copy(source, target)
                    if edit_before_publish:
                        edit_source()
                    return copied

                with (
                    patch.object(media_filesystem, "_rename_exclusive", side_effect=rename),
                    patch.object(media_filesystem, "_copy_exclusive", side_effect=copy),
                    self.assertRaisesRegex(OSError, "Source changed during copy"),
                ):
                    media_filesystem.move_without_replacing(self.source, self.target)
                self.assertEqual(self.source.read_bytes(), b"edited photo")
                if edit_before_publish:
                    self.assertEqual(list(self.root.iterdir()), [self.source])
                else:
                    self.assertEqual(self.target.read_bytes(), b"source photo")

    def test_volume_without_exclusive_rename_still_refuses_existing_files(self):
        self.target.write_bytes(b"older photo")
        with patch.object(media_filesystem, "_rename_exclusive", side_effect=OSError(errno.ENOTSUP, "unsupported")):
            with self.assertRaises(FileExistsError):
                media_filesystem.move_without_replacing(self.source, self.target)
            self.assertEqual(self.target.read_bytes(), b"older photo")
            self.target.unlink()
            media_filesystem.move_without_replacing(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b"source photo")
        self.assertFalse(self.source.exists())

    def test_failed_exclusive_copy_removes_its_partial_output(self):
        def fail_copy(reader, writer):
            writer.write(b"partial")
            raise OSError("simulated write failure")

        with (
            patch.object(media_filesystem, "_rename_exclusive", side_effect=OSError(errno.ENOTSUP, "unsupported")),
            patch.object(media_filesystem, "_copy_contents", side_effect=fail_copy),
            self.assertRaisesRegex(OSError, "simulated write failure"),
        ):
            media_filesystem.move_without_replacing(self.source, self.target)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.source.read_bytes(), b"source photo")

    @unittest.skipUnless(sys.platform == "darwin", "macOS extended attributes")
    def test_exclusive_copy_preserves_extended_attributes(self):
        xattr = "/usr/bin/xattr"
        key = "com.renamemedia.test"
        subprocess.run([xattr, "-w", key, "test metadata", str(self.source)], check=True)
        with patch.object(media_filesystem, "_rename_exclusive", side_effect=OSError(errno.ENOTSUP, "unsupported")):
            media_filesystem.move_without_replacing(self.source, self.target)
        saved = subprocess.check_output([xattr, "-p", key, str(self.target)], text=True)
        self.assertEqual(saved.strip(), "test metadata")

    def test_lost_or_replaced_copy_never_causes_source_removal(self):
        native = media_filesystem._rename_exclusive

        failures = ["removed", "replaced", "truncated"]
        if sys.platform == "darwin":
            failures.append("edited")
        for failure in failures:
            with self.subTest(failure=failure):
                self.source.write_bytes(b"source photo")
                target = self.root / failure

                def publish(source, destination, failure=failure):
                    if source == self.source:
                        raise OSError(errno.EXDEV, "cross volume")
                    native(source, destination)
                    if failure == "removed":
                        destination.unlink()
                    elif failure == "replaced":
                        other = self.root / "other"
                        other.write_bytes(b"replacement!")
                        other.replace(destination)
                    elif failure == "edited":
                        destination.write_bytes(b"edited photo")
                        os.utime(destination, (1000000000, 1000000000))
                    else:
                        destination.write_bytes(b"")

                with (
                    patch.object(media_filesystem, "_rename_exclusive", side_effect=publish),
                    self.assertRaises(OSError),
                ):
                    media_filesystem.move_without_replacing(self.source, target)
                self.assertEqual(self.source.read_bytes(), b"source photo")
                if failure == "replaced":
                    self.assertEqual(target.read_bytes(), b"replacement!")

    def test_existing_file_list_uses_the_same_output_boundaries_as_a_scan(self):
        output = self.root / "out"
        output.mkdir()
        nested = output / "album" / "export.jpg"
        unrelated = self.root / "nested" / "out" / "keep.jpg"
        files = [self.source, nested, unrelated]
        filtered = media_filesystem.exclude_output_files(files, self.root, self.root, output)
        self.assertEqual(filtered, [self.source, unrelated])
        self.assertEqual(media_filesystem.exclude_output_files(files, self.root), files)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX pipe")
    def test_changed_file_type_is_rejected_without_waiting_for_pipe_writer(self):
        os.mkfifo(self.target)
        command = """
import sys
from pathlib import Path
from src.media_filesystem import open_regular
try:
    with open_regular(Path(sys.argv[1])):
        sys.exit(1)
except OSError:
    sys.exit(0)
"""
        subprocess.run([sys.executable, "-c", command, self.target], check=True, timeout=10,
                       cwd=Path(__file__).resolve().parents[1])
