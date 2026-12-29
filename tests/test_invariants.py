"""Bounded enumeration against small, independent models of the naming rules."""

import itertools
import tempfile
import unicodedata
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from src import rename_media
from src.rename_media import MediaRenamer


def snapshot(root):
    return {path.name: path.read_bytes() for path in root.iterdir()}


class NamingProperties(unittest.TestCase):
    def test_extension_partition_and_decimal_order(self):
        # Enumerate every four-file RAW/JPG assignment and two batch boundaries.
        for extensions, limit in itertools.product(itertools.product(("jpg", "NEF"), repeat=4), (1, 50)):
            with self.subTest(extensions=extensions, limit=limit), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                fractions = ("7", "12", "120", "01")
                names = [f"{index}.{ext}" for index, ext in enumerate(extensions)]
                records = {}
                expected = {}
                for i, name in enumerate(names):
                    path = root / name
                    path.write_text(name)
                    records[str(path)] = {
                        "Model": "Camera", "DateTimeOriginal": "2026:01:01 12:00:00",
                        "SubSecTimeOriginal": fractions[i],
                    }
                    peers = [j for j in range(4) if extensions[j] == extensions[i]]
                    peers.sort(key=lambda j: (Fraction("0." + fractions[j]), names[j]))
                    suffix = "" if len(peers) == 1 else f"_{peers.index(i) + 1:03d}"
                    expected[f"Camera_20260101_120000{suffix}.{extensions[i]}"] = name.encode()

                def metadata(files, records=records, **kwargs):
                    return {str(path): records[str(path)] for path in files}

                worker = MediaRenamer()
                before = snapshot(root)
                with (
                    patch.object(worker, "get_metadata_batch", side_effect=metadata),
                    patch.object(rename_media, "METADATA_BATCH_SIZE", limit, create=True),
                ):
                    preview = worker.run_rename(root, dry_run=True)
                    self.assertEqual(snapshot(root), before)
                    live = worker.run_rename(root)
                    self.assertEqual(snapshot(root), expected)
                    self.assertEqual(preview, live)
                    again = worker.run_rename(root)
                    self.assertEqual(again["skipped"], 4)
                    self.assertEqual(snapshot(root), expected)

    def test_jpeg_allocator_reserves_originals_and_never_reuses_a_key(self):
        def key(name):
            return unicodedata.normalize("NFC", name).casefold()

        choices = ("Cam.nef", "CAM.png", "cam_001.jpg", "é.jpg", "e\u0301.png")
        prior = ("cam.jpg", "cam_002.jpg", "É.jpg")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for mask in range(1 << len(prior)):
                folder = root / str(mask)
                folder.mkdir()
                for i, name in enumerate(prior):
                    if mask & (1 << i):
                        (folder / name).touch()
                existing = {key(p.name) for p in folder.iterdir()}
                for subset in range(1 << len(choices)):
                    sources = [root / name for i, name in enumerate(choices) if subset & (1 << i)]
                    pairs = list(MediaRenamer()._conversion_targets(sources, folder))
                    reverse = list(MediaRenamer()._conversion_targets(sources[::-1], folder))
                    self.assertEqual(pairs, reverse)
                    self.assertCountEqual([src for src, _ in pairs], sources)
                    allocated = {key(dst.name) for _, dst in pairs}
                    self.assertEqual(len(allocated), len(sources))
                    self.assertTrue(allocated.isdisjoint(existing))
                    originals = {key(src.with_suffix(".jpg").name) for src in sources}
                    self.assertTrue(originals - existing <= allocated)
                    for src, dst in pairs:
                        self.assertEqual(dst.parent, folder)
                        self.assertTrue(dst.name.startswith(src.stem))
