"""Run one workload per process. See docs/optimization.md for the comparison protocol."""
import argparse
import hashlib
import json
import logging
import os
import resource
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw


def prepare(root, scenario, count):
    if scenario == "plan":
        out = root / "resize"
        out.mkdir()
        for index in range(count):
            name = f"Photo_20260101_120000_{index:05}.jpg"
            (root / name).touch()
            (out / name).touch()
        return {"convert_image": True, "dry_run": True}, (0, count, 0, count)
    if scenario in ("scan", "excluded"):
        folder = root
        if scenario == "excluded":
            folder = root / "resize"
            folder.mkdir()
            (root / "New_20260101_120000.jpg").touch()
        for index in range(count):
            (folder / f"Photo_20260101_120000_{index:05}.jpg").touch()
        return {"recursive": True, "dry_run": True}, (0, 1 if folder != root else count, 0, 0)

    convert = scenario in ("convert", "rotated")
    size = (6000, 4000) if convert else (160, 100)
    sample = root / ".sample.jpg"
    with Image.new("RGB", size, (80, 115, 160)) as image:
        draw = ImageDraw.Draw(image)
        for x in range(0, size[0], 20):
            draw.line((x, 0, x, size[1] - 1), fill=(x % 255, 55, 88))
        exif = Image.Exif()
        if scenario == "rotated":
            exif[274] = 6
        else:
            exif[272] = "Test camera"
            exif[36867] = "2026:01:01 12:00:00"
        image.save(sample, quality=93, exif=exif)
    data = sample.read_bytes()
    sample.unlink()
    for index in range(count):
        stem = "Photo_20260101_120000" if convert else "photo"
        (root / f"{stem}_{index:05}.jpg").write_bytes(data)
    if convert:
        return {"convert_image": True, "max_long_edge": 1920}, (0, count, 0, count)
    return {"dry_run": True}, (count, 0, 0, 0)


def cpu():
    return time.process_time() + sum(os.times()[2:4])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("scenario", choices=("scan", "excluded", "plan", "metadata", "convert", "rotated"))
    parser.add_argument("count", type=int)
    parser.add_argument("--exiftool", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.source.resolve()))
    from src.rename_media import MediaRenamer

    if args.exiftool:
        tool = args.exiftool.resolve(strict=True)
        os.environ["PATH"] = str(tool.parent) + os.pathsep + os.environ["PATH"]
    logging.getLogger("rename_media").setLevel(logging.WARNING)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        options, expected = prepare(root, args.scenario, args.count)
        worker = MediaRenamer()
        start_cpu = cpu()
        start = time.perf_counter()
        result = worker.run_rename(root, **options)
        elapsed = time.perf_counter() - start
        used = cpu() - start_cpu
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if tuple(result[k] for k in ("success", "skipped", "failed", "converted")) != expected:
            raise RuntimeError(result)
        digest = hashlib.sha256()
        if args.scenario in ("convert", "rotated"):
            outputs = sorted((root / "resize").iterdir())
            if len(outputs) != args.count:
                raise RuntimeError("missing JPEGs")
            for path in outputs:
                digest.update(path.name.encode())
                digest.update(path.read_bytes())
        print(json.dumps({
            "case": args.scenario, "count": args.count,
            "seconds": elapsed, "cpu_seconds": used,
            "peak_mib": peak / (1048576 if sys.platform == "darwin" else 1024),
            "stats": result,
            "jpeg_hash": digest.hexdigest() if not options.get("dry_run") else None,
        }))


if __name__ == "__main__":
    main()
