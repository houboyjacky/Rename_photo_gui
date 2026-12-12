import unittest
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch
from PIL import Image

from src.rename_media import MediaRenamer

def clean_path_input(raw_str: str) -> str:
    """Standalone tester for path input sanitization logic."""
    if not raw_str:
        return ""
    clean = raw_str.strip().strip("'\"").replace("file://", "").strip()
    if not clean:
        return ""
    p = Path(clean)
    if p.is_file():
        clean = str(p.parent)
    return clean

class TestNewFeatures(unittest.TestCase):
    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp())
        self.renamer = MediaRenamer()
        
    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_is_already_renamed(self):
        self.assertTrue(MediaRenamer.is_already_renamed("CanonEOSR5_20260802_100000.JPG"))
        self.assertTrue(MediaRenamer.is_already_renamed("iPhone13_20260802_100000_001.JPG"))
        self.assertTrue(MediaRenamer.is_already_renamed("iPhone13_20260802_100000_1000.JPG"))
        self.assertFalse(MediaRenamer.is_already_renamed("IMG_1234.JPG"))
        self.assertFalse(MediaRenamer.is_already_renamed("DSC0001.NEF"))

    def test_path_sanitization_for_file(self):
        file_path = self.test_dir / "sample.jpg"
        file_path.touch()
        
        # Test input sanitization when dragging a file vs folder
        raw_input = f"'{file_path}'"
        cleaned = clean_path_input(raw_input)
        self.assertEqual(Path(cleaned).resolve(), self.test_dir.resolve())

    def test_path_sanitization_with_spaces(self):
        spaced_dir = self.test_dir / "M.2 SSD" / "Photo"
        spaced_dir.mkdir(parents=True)
        
        # Test raw path with space
        raw_input = str(spaced_dir)
        cleaned = clean_path_input(raw_input)
        self.assertEqual(Path(cleaned).resolve(), spaced_dir.resolve())



    def test_image_resizing_lanczos(self):
        # Create a test high-res image (6000 x 4000)
        img_path = self.test_dir / "large_photo.jpg"
        img = Image.new('RGB', (6000, 4000), color='blue')
        img.save(img_path, 'JPEG', quality=95)

        out_path = self.test_dir / "resized_photo.jpg"
        success = self.renamer.convert_and_resize_image(
            img_path, 
            out_path, 
            max_long_edge=3840, 
            quality=90
        )
        self.assertTrue(success)
        self.assertTrue(out_path.exists())

        with Image.open(out_path) as resized:
            w, h = resized.size
            self.assertEqual(w, 3840)
            self.assertEqual(h, 2560) # 4000 * (3840/6000) = 2560

    def test_resize_subfolder_creation(self):
        img_path = self.test_dir / "sample.jpg"
        img = Image.new('RGB', (2000, 1000), color='green')
        img.save(img_path, 'JPEG', quality=90)
        
        # Run conversion
        with patch.object(self.renamer, "get_metadata_batch", return_value={}):
            stats = self.renamer.run_rename(
                self.test_dir,
                convert_image=True,
                max_long_edge=1920,
                jpeg_quality=85,
            )
        self.assertEqual(stats["converted"], 1)
        
        # Check original file exists in local dir
        self.assertTrue(img_path.exists())
        
        # Check resize subfolder exists and contains converted image
        resize_folder = self.test_dir / "resize"
        self.assertTrue(resize_folder.exists())
        resized_file = resize_folder / "sample.jpg"
        self.assertTrue(resized_file.exists())


if __name__ == '__main__':
    unittest.main()
