import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageOps

from src.rename_media import MediaRenamer


class ConversionSafetyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name).resolve()
        self.source = self.directory / "input"
        self.source.mkdir()
        self.output = self.directory / "output"
        self.renamer = MediaRenamer()

    @staticmethod
    def photo(path, color="green"):
        with Image.new("RGB", (320, 160), color=color) as image:
            image.save(path)
        return path

    def test_unique_jpegs_keep_existing_output_and_match_preview(self):
        image_name = "Camera_20261127_090504"
        self.photo(self.source / f"{image_name}.jpg", color="red")
        self.photo(self.source / f"{image_name}.png", color="blue")
        resize = self.output / "resize"
        resize.mkdir(parents=True)
        prior = self.photo(resize / f"{image_name}.jpg")
        prior_bytes = prior.read_bytes()
        unrelated = self.photo(self.output / "unrelated.jpg")

        options = {"output_dir": self.output, "convert_image": True, "max_long_edge": 192}
        with self.assertLogs("rename_media", "INFO") as preview_log:
            preview = self.renamer.run_rename(self.source, dry_run=True, **options)
        self.assertEqual(list(resize.iterdir()), [prior])
        actual = self.renamer.run_rename(self.source, **options)

        self.assertEqual(preview, actual)
        self.assertEqual(actual, {"success": 0, "skipped": 2, "failed": 0, "converted": 2})
        self.assertEqual(prior.read_bytes(), prior_bytes)
        names = {f"{image_name}_001.jpg", f"{image_name}_002.jpg"}
        self.assertEqual({file.name for file in resize.iterdir() if file != prior}, names)
        self.assertTrue(unrelated.is_file())
        dominant_channels = set()
        for name in names:
            self.assertTrue(any(name in line for line in preview_log.output))
            with Image.open(resize / name) as image:
                self.assertEqual(image.size, (192, 96))
                rgb = image.getpixel((0, 0))
                dominant_channels.add(rgb.index(max(rgb)))
        self.assertEqual(dominant_channels, {0, 2})

    def test_recursive_preview_and_conversion_only_use_selected_sources(self):
        child = self.source / "nested"
        child.mkdir()
        name = "Camera_20261127_090504.jpg"
        self.photo(child / name)
        nested_output = self.source / "delivery"
        nested_output.mkdir()
        self.photo(nested_output / "unrelated.jpg")
        with patch.object(self.renamer, "get_metadata_batch") as read_metadata:
            preview = self.renamer.run_rename(
                self.source, recursive=True, dry_run=True, output_dir=nested_output, convert_image=True,
            )
            self.assertFalse((nested_output / "resize").exists())
            result = self.renamer.run_rename(
                self.source, recursive=True, output_dir=nested_output, convert_image=True,
            )
        read_metadata.assert_not_called()
        self.assertEqual(preview, result)
        self.assertEqual(result["converted"], 1)
        self.assertEqual([p.name for p in (nested_output / "resize").iterdir()], [name])

    def test_generated_resize_subtree_is_not_scanned_as_input(self):
        resize = self.source / "resize"
        resize.mkdir()
        previous = self.photo(resize / "previous.jpg")
        nested = self.source / "nested"
        nested.mkdir()
        name = "Camera_20261127_090504.jpg"
        self.photo(nested / name)
        result = self.renamer.run_rename(self.source, recursive=True, convert_image=True)
        self.assertEqual(result, {"success": 0, "skipped": 1, "failed": 0, "converted": 1})
        self.assertCountEqual(resize.iterdir(), [previous, resize / name])

    def test_renamed_input_is_skipped_even_alongside_a_new_file(self):
        existing = self.photo(self.source / "Camera_20261127_090504.jpg")
        new = self.photo(self.source / "new.jpg")
        metadata = {str(new): {"Model": "Camera", "DateTimeOriginal": "2026:11:27 09:05:05"}}
        with patch.object(self.renamer, "get_metadata_batch", return_value=metadata) as read_metadata:
            stats = self.renamer.run_rename(self.source)
        self.assertEqual(read_metadata.call_args.args[0], [new])
        self.assertEqual(stats, {"success": 1, "skipped": 1, "failed": 0, "converted": 0})
        self.assertTrue(existing.is_file())

    def test_resize_symlink_is_not_used(self):
        self.output.mkdir()
        (self.source / "resize").symlink_to(self.output, target_is_directory=True)
        self.photo(self.source / "Camera_20261127_090504.jpg")
        preview = self.renamer.run_rename(self.source, dry_run=True, convert_image=True)
        actual = self.renamer.run_rename(self.source, convert_image=True)
        self.assertEqual(preview, actual)
        self.assertEqual(actual["failed"], 1)
        self.assertEqual(list(self.output.iterdir()), [])

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX special files")
    def test_scan_excludes_file_aliases_and_pipes(self):
        self.output.mkdir()
        outside = self.photo(self.output / "outside.jpg")
        (self.source / "alias.jpg").symlink_to(outside)
        (self.source / "alias_dir").symlink_to(self.output, target_is_directory=True)
        os.mkfifo(self.source / "pipe.jpg")
        real = self.photo(self.source / "inside.png")
        for recursive in (True, False):
            self.assertEqual(self.renamer.get_files(self.source, recursive), [real])

    def test_inaccessible_subfolder_does_not_discard_other_inputs(self):
        inaccessible = self.source / "unreadable"
        inaccessible.mkdir()
        real = self.photo(self.source / "inside.png")
        scandir = os.scandir

        def scan(directory):
            if directory == inaccessible:
                raise PermissionError("simulated unreadable folder")
            return scandir(directory)

        with patch("src.rename_media.os.scandir", side_effect=scan), self.assertLogs("rename_media", "WARNING") as logs:
            self.assertEqual(self.renamer.get_files(self.source, recursive=True), [real])
        self.assertIn("unreadable", logs.output[0])

    def test_failed_encoding_leaves_no_partial_jpeg(self):
        source = self.photo(self.source / "input.jpg")
        target = self.source / "result.jpg"

        def fail_save(image, path, *args, **kwargs):
            Path(path).write_bytes(b"partial jpeg")
            raise OSError("simulated encoder failure")

        with patch.object(Image.Image, "save", autospec=True, side_effect=fail_save):
            self.assertFalse(self.renamer.convert_and_resize_image(source, target))
        self.assertEqual(list(self.source.iterdir()), [source])

    def test_conversion_completed_before_stop_is_counted(self):
        source = self.photo(self.source / "Camera_20261127_090504.jpg")
        convert = self.renamer.convert_and_resize_image

        def convert_then_stop(*args, **kwargs):
            result = convert(*args, **kwargs)
            self.renamer.stop()
            return result

        with patch.object(self.renamer, "convert_and_resize_image", side_effect=convert_then_stop):
            result = self.renamer.run_rename(self.source, convert_image=True)
        self.assertEqual(result["converted"], 1)
        self.assertTrue((self.source / "resize" / source.name).is_file())

    def test_all_exif_orientations_preserve_reference_pixels_and_metadata(self):
        source = self.source / "photo.jpg"
        reference = self.directory / "reference.jpg"
        for orientation in range(1, 9):
            with self.subTest(orientation=orientation):
                with Image.new("RGB", (80, 60), "red") as photo:
                    photo.paste("blue", (0, 0, 50, 30))
                    exif = Image.Exif()
                    exif[274] = orientation
                    exif[272] = "Sample camera"
                    photo.save(source, exif=exif)
                with Image.open(source) as photo:
                    oriented = ImageOps.exif_transpose(photo)
                    size = tuple(side // 2 for side in oriented.size)
                    resized = oriented.resize(size, Image.Resampling.LANCZOS)
                    resized.save(reference, quality=90, optimize=True, exif=oriented.info["exif"])
                target = self.output / f"{orientation}.jpg"
                self.assertTrue(self.renamer.convert_and_resize_image(source, target, max_long_edge=40))
                self.assertEqual(target.read_bytes(), reference.read_bytes())

    def test_conversion_does_not_follow_a_file_swapped_after_scan(self):
        selected = self.photo(self.source / "Cam_20260101_120000.jpg")
        unrelated = self.photo(self.directory / "private.jpg", color="red")
        original = unrelated.read_bytes()
        convert = self.renamer.convert_and_resize_image

        def swap_then_convert(*args):
            selected.unlink()
            selected.symlink_to(unrelated)
            return convert(*args)

        with patch.object(self.renamer, "convert_and_resize_image", side_effect=swap_then_convert):
            stats = self.renamer.run_rename(self.source, convert_image=True)
        self.assertEqual(stats["failed"], 1)
        self.assertEqual(stats["converted"], 0)
        self.assertFalse((self.source / "resize" / selected.name).exists())
        self.assertEqual(unrelated.read_bytes(), original)

    def test_output_scan_failure_precedes_any_per_file_work(self):
        root = self.source
        (root / "resize").mkdir()
        self.photo(root / "Camera_20260101_120000.jpg")
        self.photo(root / "Camera_20260101_120001.jpg")
        scan = os.scandir

        def fail_output(path):
            if path == root / "resize":
                raise PermissionError("output is unreadable")
            return scan(path)

        with (
            patch("os.scandir", side_effect=fail_output),
            patch.object(self.renamer, "convert_and_resize_image") as convert,
            self.assertLogs("rename_media", "ERROR"),
        ):
            result = self.renamer.run_rename(root, convert_image=True)
        self.assertEqual(result["failed"], 2)
        convert.assert_not_called()
