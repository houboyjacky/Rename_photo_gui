
import unittest
import shutil
import tempfile
from pathlib import Path
import sys
import os

# Add src to path
project_root = Path(__file__).parent.parent
sys.path.append(str(project_root / "src"))

from rename_media import MediaRenamer

class TestExtensionGrouping(unittest.TestCase):
    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp())
        self.renamer = MediaRenamer()
        
    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_extension_independent_counters(self):
        # Scenario: 
        # Time 1: 2 JPGs, 2 NEFs (Expect _001, _002 for each)
        # Time 2: 1 JPG, 1 NEF (Expect no suffix for each)
        
        files = {
            "A1.jpg": ("2026:02:15 00:00:00", "10"),
            "A2.jpg": ("2026:02:15 00:00:00", "20"),
            "A1.nef": ("2026:02:15 00:00:00", "10"),
            "A2.nef": ("2026:02:15 00:00:00", "20"),
            "B.jpg":  ("2026:02:15 00:00:01", "00"),
            "B.nef":  ("2026:02:15 00:00:01", "00"),
        }
        
        mock_meta = {}
        for fname, (dt, subsec) in files.items():
            p = self.test_dir / fname
            p.touch()
            mock_meta[str(p.resolve())] = {
                'Model': 'Cam',
                'DateTimeOriginal': dt,
                'SubSecTimeOriginal': subsec
            }

        # Monkey patch
        self.renamer.get_metadata_batch = lambda files, **kwargs: mock_meta
        
        # Run
        self.renamer.run_rename(self.test_dir, recursive=False, dry_run=False)
        
        # Check
        actual_names = sorted([f.name for f in self.test_dir.iterdir()])
        print("Actual files:", actual_names)
        
        # Time 1 (Multiples) -> Should have suffixes
        self.assertIn("Cam_20260215_000000_001.jpg", actual_names)
        self.assertIn("Cam_20260215_000000_002.jpg", actual_names)
        self.assertIn("Cam_20260215_000000_001.nef", actual_names)
        self.assertIn("Cam_20260215_000000_002.nef", actual_names)
        
        # Time 2 (Singles) -> No suffixes
        self.assertIn("Cam_20260215_000001.jpg", actual_names)
        self.assertIn("Cam_20260215_000001.nef", actual_names)

if __name__ == '__main__':
    unittest.main()
