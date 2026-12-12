import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.rename_media import MediaRenamer


class RenameSafetyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "source.jpg"
        self.source.write_bytes(b"source")
        self.output = self.root / "output"
        self.renamer = MediaRenamer()
        self.target = self.output / "Camera_20261127_090504.jpg"
        metadata = patch.object(self.renamer, "get_metadata_batch", side_effect=self.metadata)
        metadata.start()
        self.addCleanup(metadata.stop)

    @staticmethod
    def metadata(files, **kwargs):
        return {
            str(path): {"Model": "Camera", "DateTimeOriginal": "2026:11:27 09:05:04"}
            for path in files
        }

    def test_destination_created_after_check_is_not_overwritten(self):
        def progress(current, total, message):
            if message.startswith("Renaming "):
                self.target.write_bytes(b"existing")

        actual = self.renamer.run_rename(self.root, output_dir=self.output, progress_callback=progress)
        self.assertEqual(actual, {"success": 0, "skipped": 0, "failed": 1, "converted": 0})
        self.assertEqual(self.source.read_bytes(), b"source")
        self.assertEqual(self.target.read_bytes(), b"existing")

    def test_dry_run_and_real_run_report_the_same_collision(self):
        self.output.mkdir()
        self.target.symlink_to(self.output / "missing.jpg")
        preview = self.renamer.run_rename(self.root, output_dir=self.output, dry_run=True)
        actual = self.renamer.run_rename(self.root, output_dir=self.output)
        self.assertEqual(preview, actual)
        self.assertEqual(actual["failed"], 1)
        self.assertTrue(self.target.is_symlink())
        self.assertTrue(self.source.exists())

    def test_output_directory_failure_is_counted(self):
        self.output.write_text("already a file")
        for output in (self.output, self.output / "child"):
            for dry_run in (True, False):
                with self.subTest(output=output, dry_run=dry_run):
                    stats = self.renamer.run_rename(self.root, output_dir=output, dry_run=dry_run)
                    self.assertEqual(stats["failed"], 1)
                    self.assertTrue(self.source.exists())

    def test_stop_interrupts_work_within_a_collision_group(self):
        for number in range(3):
            (self.root / f"{number}.jpg").write_bytes(b"photo")

        def progress(current, total, message):
            if message.startswith("Renaming ") and current == 2:
                self.renamer.stop()

        stats = self.renamer.run_rename(self.root, progress_callback=progress)
        self.assertEqual(stats["success"], 1)
        self.assertTrue((self.root / "1.jpg").exists())
        self.assertTrue(self.source.exists())
