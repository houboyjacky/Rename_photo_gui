import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.media_filesystem import volume_ignores_case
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
        metadata_patch = patch.object(self.renamer, "get_metadata_batch", side_effect=self.metadata)
        self.read_metadata = metadata_patch.start()
        self.addCleanup(metadata_patch.stop)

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

    def test_preview_reserves_case_conflicts_only_on_case_insensitive_destinations(self):
        other = self.root / "second.jpg"
        other.write_bytes(b"second")
        probe = self.root / "CaseProbe"
        probe.touch()
        ignores_case = probe.with_name("caseprobe").exists()
        self.assertEqual(volume_ignores_case(self.output), ignores_case)

        def metadata(files):
            result = self.metadata(files)
            if str(other) in result:
                result[str(other)]["Model"] = "camera"
            return result

        self.read_metadata.side_effect = metadata
        preview = self.renamer.run_rename(self.root, dry_run=True, output_dir=self.output)
        self.assertFalse(self.output.exists())
        self.assertEqual(self.source.read_bytes(), b"source")
        self.assertEqual(other.read_bytes(), b"second")

        actual = self.renamer.run_rename(self.root, output_dir=self.output)
        self.assertEqual(preview, actual)
        self.assertEqual(actual["success"], 1 if ignores_case else 2)
        self.assertEqual(actual["failed"], 1 if ignores_case else 0)
        self.assertEqual(self.target.read_bytes(), b"source")
        other_location = other if ignores_case else self.output / "camera_20261127_090504.jpg"
        self.assertEqual(other_location.read_bytes(), b"second")

    def test_limiting_collisions_to_the_actual_target_directory(self):
        folders = [self.root / "first", self.root / "second"]
        for folder in folders:
            folder.mkdir()
        self.source.unlink()
        first = folders[0] / "first.jpg"
        second = folders[1] / "second.jpg"
        first.write_bytes(b"first")
        second.write_bytes(b"second")

        def metadata(files):
            result = self.metadata(files)
            result[str(second)]["Model"] = "camera"
            return result

        self.read_metadata.side_effect = metadata
        preview = self.renamer.run_rename(self.root, recursive=True, dry_run=True)
        actual = self.renamer.run_rename(self.root, recursive=True)
        self.assertEqual(preview, actual)
        self.assertEqual(actual["success"], 2)
        self.assertEqual(actual["failed"], 0)

    def test_recursive_scan_excludes_output_and_resize_by_directory_identity(self):
        self.output.mkdir()
        alias = self.output.with_name("OUTPUT")
        if not alias.exists():
            self.skipTest("Requires a case-insensitive filesystem")
        resize = self.root / "Resize"
        resize.mkdir()
        generated = resize / "old.jpg"
        previous = self.output / "keep.jpg"
        generated.write_bytes(b"old thumbnail")
        previous.write_bytes(b"prior export")

        preview = self.renamer.run_rename(self.root, recursive=True, dry_run=True, output_dir=alias)
        self.assertEqual(preview["success"], 2)
        self.assertNotIn(previous, self.read_metadata.call_args.args[0])

        preview = self.renamer.run_rename(
            self.root, recursive=True, dry_run=True, output_dir=self.root.with_name(self.root.name.upper()),
        )
        self.assertEqual(preview["success"], 2)
        self.assertNotIn(generated, self.read_metadata.call_args.args[0])
        self.assertIn(self.source, self.read_metadata.call_args.args[0])
        self.assertEqual(previous.read_bytes(), b"prior export")
        self.assertEqual(generated.read_bytes(), b"old thumbnail")

    def test_output_parent_does_not_exclude_source_tree(self):
        subdirectory = self.root / "input"
        subdirectory.mkdir()
        self.source.rename(subdirectory / self.source.name)
        result = self.renamer.run_rename(subdirectory, recursive=True, output_dir=self.root)
        self.assertEqual(result["success"], 1)
        self.assertEqual((self.root / "Camera_20261127_090504.jpg").read_bytes(), b"source")

    def test_recursive_scan_prunes_only_selected_outputs_before_opening(self):
        self.output.mkdir()
        nested = self.root / "input" / "output"
        nested.mkdir(parents=True)
        (nested / "another.jpg").touch()
        (self.output / "untouched.jpg").touch()
        with patch("os.scandir", wraps=os.scandir) as scan:
            stats = self.renamer.run_rename(self.root, recursive=True, output_dir=self.output, dry_run=True)
        self.assertEqual(stats["success"], 2)
        self.assertCountEqual([call.args[0] for call in scan.call_args_list], [self.root, nested.parent, nested])
