import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from src import rename_media
from src.rename_media import MediaRenamer


class MetadataTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.renamer = MediaRenamer()

    def test_exiftool_gets_absolute_literal_filenames(self):
        photo = Path("-照片 01.jpg")
        reply = [
            {"SourceFile": str(photo.absolute()), "ExtraTag": "unchanged"},
            {"SourceFile": str(self.root / "unexpected.jpg"), "Model": "wrong file"},
        ]
        with (
            patch.object(self.renamer, "get_exiftool_cmd", return_value=["exiftool"]),
            patch.object(self.renamer, "_run_exiftool", return_value=subprocess.CompletedProcess(
                [], 1, json.dumps(reply), "one record failed"
            )) as run,
            self.assertLogs("rename_media", "WARNING") as log,
        ):
            metadata = self.renamer.get_metadata_batch([photo])
        self.assertEqual(run.call_args.args[0], ["exiftool", "-j", "-n", "--", os.path.abspath(photo)])
        self.assertEqual(metadata, {str(photo.resolve()): reply[0]})
        self.assertIn("one record failed", log.output[0])

    def test_rename_only_requests_consumed_tags_and_keeps_error_records(self):
        photo = self.root / "camera.jpg"
        photo.touch()
        failed = {"SourceFile": str(photo), "Error": "Invalid", "FileModifyDate": "2026:01:01 12:00:00"}
        with (
            patch.object(self.renamer, "get_exiftool_cmd", return_value=["exiftool"]),
            patch.object(self.renamer, "_run_exiftool", return_value=subprocess.CompletedProcess(
                [], 1, json.dumps([failed]), "Bad image"
            )) as run,
            self.assertLogs("rename_media", "WARNING"),
        ):
            stats = self.renamer.run_rename(self.root)
            self.assertEqual(stats["failed"], 1)
            self.assertTrue(photo.exists())
            options = run.call_args.args[0]
            self.assertEqual(options[-2:], ["--", str(photo)])
            expected = {"-Error", "-Model", "-Make", "-CameraModelName", "-DateTimeOriginal",
                        "-SubSecTimeOriginal", "-FileModifyDate", "-TrackCreateDate", "-CreateDate",
                        "-MediaCreateDate"}
            self.assertEqual(set(options[3:-2]), expected)
            self.renamer.get_metadata_batch([photo])
            self.assertEqual(run.call_args.args[0], ["exiftool", "-j", "-n", "--", str(photo)])

    def test_malformed_metadata_is_reported(self):
        with (
            patch.object(self.renamer, "get_exiftool_cmd", return_value=["exiftool"]),
            patch.object(self.renamer, "_run_exiftool", return_value=subprocess.CompletedProcess([], 0, "{", "")),
            self.assertLogs("rename_media", "ERROR") as log,
        ):
            self.assertEqual(self.renamer.get_metadata_batch([self.root / "photo.jpg"]), {})
        self.assertIn("ExifTool batch failed", log.output[0])

    def test_parent_traversal_after_a_symlink_is_not_collapsed(self):
        album = self.root / "album"
        deeper = album / "subfolder"
        deeper.mkdir(parents=True)
        (self.root / "alias").symlink_to(deeper, target_is_directory=True)
        photo = self.root / "alias" / ".." / "camera.jpg"
        record = {"SourceFile": str(photo), "Model": "Example Camera"}
        with (
            patch.object(self.renamer, "get_exiftool_cmd", return_value=["exiftool"]),
            patch.object(self.renamer, "_run_exiftool", return_value=subprocess.CompletedProcess(
                [], 0, json.dumps([record]), ""
            )) as run,
        ):
            result = self.renamer.get_metadata_batch([photo])
        self.assertEqual(run.call_args.args[0][-1], str(photo))
        self.assertEqual(result, {str(album / "camera.jpg"): record})

    def test_hung_child_is_reaped_after_timeout(self):
        launch = subprocess.Popen
        spawned = []

        def tracked(*args, **kwargs):
            process = launch(*args, **kwargs)
            spawned.append(process)
            return process

        with (
            patch.object(self.renamer, "get_exiftool_cmd", return_value=[sys.executable, "-c", "import time; time.sleep(5)"]),
            patch.object(rename_media, "METADATA_TIMEOUT_SECONDS", 0.1),
            patch.object(rename_media.subprocess, "Popen", side_effect=tracked),
            self.assertLogs("rename_media", "ERROR") as log,
        ):
            self.assertEqual(self.renamer.get_metadata_batch([self.root / "photo.jpg"]), {})
        self.assertIn("timed out", log.output[0])
        self.assertIsNotNone(spawned[0].returncode)

    def test_stop_reaps_metadata_child_without_waiting_for_deadline(self):
        launch = subprocess.Popen
        timers = []
        children = []

        def tracked(*args, **kwargs):
            child = launch(*args, **kwargs)
            children.append(child)
            timer = threading.Timer(0.05, self.renamer.stop)
            timers.append(timer)
            timer.start()
            return child

        with (
            patch.object(rename_media.subprocess, "Popen", side_effect=tracked),
            patch.object(rename_media, "METADATA_TIMEOUT_SECONDS", 3),
            self.assertLogs("rename_media", "WARNING"),
        ):
            result = self.renamer._run_exiftool([sys.executable, "-c", "import time; time.sleep(5)"])
        for timer in timers:
            timer.join()
        self.assertIsNone(result)
        self.assertIsNotNone(children[0].returncode)

    def test_date_fallback_uses_valid_later_tags(self):
        cases = [
            ({"DateTimeOriginal": "0000:00:00 00:00:00", "CreateDate": "2026-11-27T09:05:04Z"}, "20261127_090504"),
            ({"DateTimeOriginal": "20261127090504"}, "20261127_090504"),
            ({"FileModifyDate": "2026:11:27 09:05:04+08:00"}, "20261127_090504"),
            ({"FileModifyDate": "2026:13:27 09:05:04"}, None),
        ]
        for meta, expected in cases:
            with self.subTest(meta=meta):
                self.assertEqual(self.renamer.parse_date(meta), expected)

    def test_capture_subseconds_order_files_across_batches(self):
        late = self.root / "a_late.jpg"
        early = self.root / "z_early.jpg"
        late.write_bytes(b"later")
        early.write_bytes(b"earlier")

        def metadata(paths):
            return {
                str(path): {
                    "Model": "Camera", "DateTimeOriginal": "2026:11:27 09:05:04",
                    "SubSecTimeOriginal": "2026:11:27 09:05:04." + ("7" if path == late else "12") + "+08:00",
                }
                for path in paths
            }

        with (
            patch.object(self.renamer, "get_metadata_batch", side_effect=metadata) as batches,
            patch.object(rename_media, "METADATA_BATCH_SIZE", 1),
        ):
            result = self.renamer.run_rename(self.root)
        self.assertEqual(result["success"], 2)
        self.assertEqual(batches.call_count, 2)
        self.assertEqual((self.root / "Camera_20261127_090504_001.jpg").read_bytes(), b"earlier")
        self.assertEqual((self.root / "Camera_20261127_090504_002.jpg").read_bytes(), b"later")

    def test_exiftool_error_keeps_unreadable_media_under_its_original_name(self):
        photo = self.root / "photo.jpg"
        photo.touch()
        metadata = {str(photo): {"Error": "Unsupported file", "FileModifyDate": "2026:11:27 09:05:04"}}
        with patch.object(self.renamer, "get_metadata_batch", return_value=metadata):
            stats = self.renamer.run_rename(self.root)
        self.assertEqual(stats["failed"], 1)
        self.assertEqual(list(self.root.iterdir()), [photo])


class CLITests(unittest.TestCase):
    def test_cli_without_rich_still_invokes_rename(self):
        stdout = io.StringIO()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            photo = root / "新照片.jpg"
            photo.touch()
            records = {str(photo): {"Model": "Camera", "DateTimeOriginal": "2026:11:27 09:05:04"}}
            with (
                contextlib.redirect_stdout(stdout),
                patch.object(sys, "argv", ["rename_media", str(root)]),
                patch.object(rename_media, "HAVE_RICH", False),
                patch.object(MediaRenamer, "check_exiftool", return_value=True),
                patch.object(MediaRenamer, "get_metadata_batch", return_value=records),
            ):
                rename_media.main()
            self.assertIn("Done. Stats:", stdout.getvalue())
            self.assertTrue((root / "Camera_20261127_090504.jpg").is_file())

    def test_cli_rejects_a_file_as_root(self):
        with (
            patch.object(sys, "argv", ["rename_media", __file__]),
            patch.object(rename_media, "HAVE_RICH", False),
            patch.object(MediaRenamer, "check_exiftool", return_value=True),
            self.assertLogs(level="ERROR"),
        ):
            with self.assertRaises(SystemExit) as error:
                rename_media.main()
        self.assertEqual(error.exception.code, 1)

    def test_core_import_defers_terminal_and_image_dependencies(self):
        result = subprocess.run(
            [sys.executable, "-c",
             ("import sys; from src.rename_media import MediaRenamer; "
             "print([m for m in ('rich.progress', 'PIL.Image', 'src.media_cli') if m in sys.modules])")],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, check=True, timeout=15,
        )
        self.assertEqual(result.stdout.strip(), "[]")

    @unittest.skipUnless(rename_media.HAVE_RICH, "Rich terminal output")
    def test_rich_cli_reports_real_stats_and_treats_brackets_as_filename_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            photo = root / "[sample].jpg"
            photo.touch()
            stdout = io.StringIO()
            records = {str(photo): {"Model": "Camera", "CreateDate": "2026:01:01 12:00:00"}}
            with (
                contextlib.redirect_stdout(stdout),
                patch.object(sys, "argv", ["rename_media", str(root), "--dry-run"]),
                patch.object(MediaRenamer, "check_exiftool", return_value=True),
                patch.object(MediaRenamer, "get_metadata_batch", return_value=records),
                patch.dict(os.environ, {"COLUMNS": "120"}),
            ):
                rename_media.main()
            self.assertIn("Execution Summary", stdout.getvalue())
            self.assertIn("[sample].jpg", stdout.getvalue())
            self.assertEqual(list(root.iterdir()), [photo])
