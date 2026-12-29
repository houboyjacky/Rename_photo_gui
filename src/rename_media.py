#!/usr/bin/env python3
"""
Batch Media Renaming Tool - Core Logic & CLI
Author: Antigravity (Google Deepmind)
Target Python Version: 3.8+ (Compatible with 3.14)
"""

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import List, Dict, Optional, Callable

if __package__:
    from .media_filesystem import (
        open_regular,
        output_matcher,
        move_without_replacing,
        prepare_directory,
        volume_ignores_case,
    )
else:
    from media_filesystem import (
        open_regular,
        output_matcher,
        move_without_replacing,
        prepare_directory,
        volume_ignores_case,
    )


# Rich Imports (CLI Only)
try:
    from rich.logging import RichHandler
    from rich.console import Console
    from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn
    from rich.table import Table
    from rich.theme import Theme
    HAVE_RICH = True
except ImportError:
    HAVE_RICH = False

# Logger Configuration (Library level)
logger = logging.getLogger("rename_media")

# PIL Imports
try:
    from PIL import Image, ImageOps
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False


SUPPORTED_EXTENSIONS = {
    # RAW
    '.NEF', '.NRW', '.RAF', '.ARW', '.CR2', '.CR3', '.DNG',
    # Photos
    '.JPG', '.JPEG', '.PNG', '.HEIC',
    # Videos
    '.MP4', '.MOV'
}
PHOTO_EXTENSIONS = SUPPORTED_EXTENSIONS - {'.MP4', '.MOV'}
METADATA_BATCH_SIZE = 50
METADATA_TIMEOUT_SECONDS = 120


DATE_TAGS = [
    'SubSecTimeOriginal',
    'DateTimeOriginal',
    'CreateDate',
    'MediaCreateDate',
    'TrackCreateDate',
    'FileModifyDate'
]


MODEL_TAGS = ("Model", "CameraModelName", "Make")


class _RenameBatch(list):
    """Internal file list requesting only naming fields, including error status."""

    options = tuple(f"-{tag}" for tag in (*DATE_TAGS, *MODEL_TAGS, "Error"))


class MediaRenamer:
    """Core logic for scanning, metadata extraction, renaming, and image conversion."""

    def __init__(self):
        self.stop_requested = False

    @staticmethod
    def is_already_renamed(filename_or_path) -> bool:
        """Check if file stem already conforms to MODEL_YYYYMMDD_HHMMSS(_XXX) rule."""
        stem = filename_or_path.stem if isinstance(filename_or_path, Path) else Path(filename_or_path).stem
        return bool(re.fullmatch(r'[A-Za-z0-9_-]+_\d{8}_\d{6}(?:_\d{3,})?', stem))

    def convert_and_resize_image(self, 
                                 src_path: Path, 
                                 dst_path: Path, 
                                 max_long_edge: Optional[int] = None, 
                                 quality: int = 90) -> bool:
        """
        Convert and resize image to JPEG format using LANCZOS algorithm.
        Preserves EXIF metadata and auto-rotates based on orientation.
        """
        if not HAVE_PIL:
            logger.error("Pillow library is required for image conversion.")
            return False

        try:
            with open_regular(src_path) as reader, Image.open(reader) as source:
                # ImageOps returns a full copy even when there's no rotation.
                img = source
                if source.getexif().get(274, 1) in range(2, 9):
                    img = ImageOps.exif_transpose(source)
                    # The transposed image owns its pixels. Release the input before resizing.
                    source.close()

                # Preserve EXIF metadata if present
                exif_data = img.info.get('exif')

                w, h = img.size
                long_edge = max(w, h)

                if max_long_edge and max_long_edge > 0 and long_edge > max_long_edge:
                    scale = max_long_edge / float(long_edge)
                    new_w = max(1, int(round(w * scale)))
                    new_h = max(1, int(round(h * scale)))
                    # Use LANCZOS for optimal photo downscaling quality
                    resample_filter = getattr(Image, 'Resampling', Image).LANCZOS
                    img = img.resize((new_w, new_h), resample_filter)

                # Convert non-RGB modes to RGB for JPEG saving
                if img.mode in ("RGBA", "P", "LA", "1", "CMYK"):
                    img = img.convert("RGB")

                dst_path.parent.mkdir(parents=True, exist_ok=True)

                save_kwargs = {'quality': max(1, min(100, quality)), 'optimize': True}
                if exif_data:
                    save_kwargs['exif'] = exif_data

                with TemporaryDirectory(prefix=".rename-media-", dir=dst_path.parent) as staging:
                    staged = Path(staging) / "image.jpg"
                    img.save(staged, 'JPEG', **save_kwargs)
                    move_without_replacing(staged, dst_path)
                return True
        except Exception as e:
            logger.error(f"Image conversion failed for {src_path.name}: {e}")
            return False

    def is_bundled(self) -> bool:
        """Check if running inside a PyInstaller bundle."""
        return getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS')

    def get_exiftool_cmd(self) -> List[str]:
        """Determine the ExifTool command path (bundled or system)."""
        if self.is_bundled():
            bundle_dir = sys._MEIPASS
            exiftool_path = os.path.join(bundle_dir, 'exiftool_dist', 'exiftool')
            perl = "/usr/bin/perl" if sys.platform == "darwin" else shutil.which("perl")
            if perl and os.path.isfile(perl) and os.path.isfile(exiftool_path):
                # The bundled tool should not load user ExifTool configuration.
                return [perl, exiftool_path, "-config", ""]

        exiftool = shutil.which("exiftool")
        if exiftool:
            return [str(Path(exiftool).absolute())]
        return []

    def check_exiftool(self) -> bool:
        """Verify ExifTool availability."""
        return bool(self.get_exiftool_cmd())


    def get_files(self, root_path: Path, recursive: bool, extensions: Optional[List[str]] = None) -> List[Path]:
        """Scan directories for regular media files without following entry symlinks."""
        return list(self._iter_files(Path(root_path), recursive, extensions))

    def _iter_files(self, root_path, recursive, extensions, *outputs):
        excluded = output_matcher(root_path, *outputs) if recursive and outputs else None
        valid_exts = {f".{ext.upper().lstrip('.')}" for ext in (extensions or SUPPORTED_EXTENSIONS)}
        directories = [root_path]
        while directories and not self.stop_requested:
            directory = directories.pop()
            try:
                with os.scandir(directory) as entries:
                    for item in entries:
                        if self.stop_requested:
                            return
                        if item.name.startswith('.'):
                            continue
                        if recursive and item.is_dir(follow_symlinks=False):
                            child = directory / item.name
                            if excluded is None or not excluded(child):
                                directories.append(child)
                        elif os.path.splitext(item.name)[1].upper() in valid_exts and item.is_file(follow_symlinks=False):
                            yield directory / item.name
            except OSError as error:
                if directory == root_path:
                    raise
                logger.warning(f"Cannot scan {directory}: {error}")

    def _run_exiftool(self, cmd):
        startupinfo = None
        if os.name == "nt":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        deadline = time.monotonic() + METADATA_TIMEOUT_SECONDS
        with subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", errors="replace", startupinfo=startupinfo,
        ) as process:
            try:
                while not self.stop_requested:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(cmd, METADATA_TIMEOUT_SECONDS)
                    try:
                        stdout, stderr = process.communicate(timeout=min(remaining, 0.25))
                        return subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)
                    except subprocess.TimeoutExpired:
                        continue
                return None
            finally:
                if process.poll() is None:
                    process.kill()

    def get_metadata_batch(self, files: List[Path], batch_size: int = METADATA_BATCH_SIZE,
                           progress_callback: Optional[Callable] = None) -> Dict[str, Dict]:
        """Batch retrieve metadata using ExifTool."""
        options = files.options if isinstance(files, _RenameBatch) else ()
        metadata_map = {}
        total = len(files)
        base_cmd = self.get_exiftool_cmd()
        if not base_cmd:
            logger.error("ExifTool is not available")
            return {}

        for i in range(0, total, batch_size):
            if self.stop_requested:
                break
            batch = files[i : i + batch_size]
            # Path.absolute keeps parent traversal through links for the OS to resolve.
            batch_paths = [str(Path(path).absolute()) for path in batch]
            requested = {os.path.normcase(path): path for path in batch_paths}
            cmd = [*base_cmd, "-j", "-n", *options, "--", *batch_paths]

            try:
                result = self._run_exiftool(cmd)
                if result is None:
                    break
                if result.returncode:
                    reason = result.stderr.strip().splitlines()[:1]
                    logger.warning(f"ExifTool exited with code {result.returncode}: {''.join(reason)[:500]}")
                records = json.loads(result.stdout)
                if not isinstance(records, list):
                    raise ValueError("expected a JSON list")
                for entry in records:
                    source_file = entry.get("SourceFile") if isinstance(entry, dict) else None
                    if isinstance(source_file, str):
                        requested_path = requested.get(os.path.normcase(str(Path(source_file).absolute())))
                        if requested_path is not None:
                            metadata_map[str(Path(requested_path).resolve())] = entry
            except subprocess.TimeoutExpired:
                logger.error(f"ExifTool timed out after {METADATA_TIMEOUT_SECONDS:g}s for a batch of {len(batch)} files")
            except (OSError, ValueError) as error:
                logger.error(f"ExifTool batch failed: {error}")

            if progress_callback:
                progress_callback(i + len(batch), total, "Extracting Metadata...")
        return metadata_map

    def parse_date(self, meta: Dict, timezone_offset: Optional[str] = None) -> Optional[str]:
        """Use the first valid capture timestamp, then the file's modification date."""
        for tag in DATE_TAGS:
            if tag == "SubSecTimeOriginal":
                continue
            raw = str(meta.get(tag) or "").strip()
            if re.match(r"^[0-9]{14}(?![0-9])", raw):
                value, fmt = raw[:14], "%Y%m%d%H%M%S"
            elif len(raw) >= 19:
                value = raw[:19].replace("T", " ")
                fmt = "%Y-%m-%d %H:%M:%S" if value[4] == "-" else "%Y:%m:%d %H:%M:%S"
            else:
                continue
            try:
                return datetime.strptime(value, fmt).strftime("%Y%m%d_%H%M%S")
            except ValueError:
                continue
        return None

    @staticmethod
    def _subseconds(meta):
        raw = str(meta.get("SubSecTimeOriginal") or "")
        fraction = re.search(r"\.([0-9]+)", raw)
        digits = fraction.group(1) if fraction else (raw if re.fullmatch(r"[0-9]+", raw) else "")
        return int(digits[:9].ljust(9, "0"))

    def get_model_name(self, meta: Dict) -> str:
        """Extract and sanitize device model name."""
        for tag in MODEL_TAGS:
            value = str(meta.get(tag) or "").strip()
            if value:
                model = re.sub(r"[^A-Za-z0-9-]+", "_", value).strip("_")
                return model[:32] or "UnknownModel"
        return "UnknownModel"

    def stop(self):
        """Signal the renamer to cancel/stop the ongoing process."""
        self.stop_requested = True
        logger.warning("使用者請求中斷執行 (stop requested)...")

    def run_rename(self, 
                   root_path: Path, 
                   recursive: bool = False, 
                   dry_run: bool = False, 
                   timezone_offset: str = None,
                   extensions: List[str] = None,
                   output_dir: Optional[Path] = None,
                   convert_image: bool = False,
                   max_long_edge: Optional[int] = None,
                   jpeg_quality: int = 90,
                   progress_callback: Callable = None) -> Dict[str, int]:
        """
        Execute the renaming process using a 2-pass approach:
        1. Calculate target base names for ALL files (skip if already conforming to naming rule).
        2. Resolve collisions (group by base name) and assign final names.
        3. Perform image conversion/resizing if enabled.
        """
        self.stop_requested = False
        stats = {"success": 0, "skipped": 0, "failed": 0, "converted": 0}

        root_path = root_path.resolve()
        output_dir = output_dir.resolve() if output_dir else None
        if output_dir is not None and output_dir != root_path:
            try:
                if output_dir.samefile(root_path):
                    output_dir = root_path
            except OSError:
                # An output directory that does not exist yet is valid.
                pass
        resize_dir = (output_dir or root_path) / "resize"
        
        # 1. Scan
        if progress_callback:
            progress_callback(0, 0, "Scanning files...")
        processed_files = []
        pending_renames = []
        skipped = 0
        for path in self._iter_files(root_path, recursive, extensions, output_dir, resize_dir):
            if self.is_already_renamed(path):
                skipped += 1
                if convert_image:
                    processed_files.append(path)
            else:
                pending_renames.append(path)
        if self.stop_requested or not (skipped or pending_renames):
            return stats
        stats["skipped"] = skipped
        local_conversion = convert_image and (output_dir is None or output_dir == root_path)

        total = len(pending_renames)
        if total:
            # Read only naming fields one batch at a time.
            if progress_callback:
                progress_callback(0, total, f"Extracting Metadata for {total} files...")
            groups = defaultdict(list)
            for start in range(0, total, METADATA_BATCH_SIZE):
                if self.stop_requested:
                    break
                batch = _RenameBatch(pending_renames[start : start + METADATA_BATCH_SIZE])
                metadata = self.get_metadata_batch(batch)
                if self.stop_requested:
                    break
                for path in batch:
                    meta = metadata.get(str(path), {})
                    error = meta.get("Error")
                    date = self.parse_date(meta, timezone_offset) if not error else None
                    if date is None:
                        reason = error or ("No usable date" if meta else "No metadata")
                        logger.warning(f"{path}: {reason}")
                        stats["failed"] += 1
                        if local_conversion:
                            processed_files.append(path)
                        continue
                    base_name = f"{self.get_model_name(meta)}_{date}"
                    groups[base_name, path.suffix.lower()].append((path, self._subseconds(meta)))
                if progress_callback:
                    progress_callback(start + len(batch), total, "Extracting Metadata...")

            if self.stop_requested:
                return stats
            if output_dir and groups:
                try:
                    prepare_directory(output_dir, dry_run)
                except OSError as e:
                    logger.error(f"Cannot use output directory {output_dir}: {e}")
                    stats["failed"] += sum(len(group) for group in groups.values())
                    return stats

            processed_count = 0
            preview_paths = set()
            ignores_case = lru_cache(maxsize=None)(volume_ignores_case)
            for (base_name, _), group in sorted(groups.items()):
                if self.stop_requested:
                    break

                group.sort(key=lambda item: (item[1], item[0].name, item[0]))
                for sequence, (original_path, _) in enumerate(group, start=1):
                    if self.stop_requested:
                        break
                    suffix = f"_{sequence:03d}" if len(group) > 1 else ""
                    final_name = f"{base_name}{suffix}{original_path.suffix}"
                    target_parent = output_dir or original_path.parent
                    target_path = target_parent / final_name
                    preview_path = target_path
                    if dry_run and ignores_case(target_parent):
                        preview_path = target_parent / final_name.lower()

                    same_path = target_path == original_path
                    if not same_path and (os.path.lexists(target_path) or preview_path in preview_paths):
                        logger.warning(f"Target conflicts with an existing or planned file, skipping: {target_path}")
                        stats["failed"] += 1
                        if local_conversion:
                            processed_files.append(original_path)
                        continue

                    processed_count += 1
                    if progress_callback:
                        progress_callback(processed_count, total, f"Renaming {original_path.name} -> {final_name}")
                    if self.stop_requested:
                        break

                    if same_path:
                        stats["skipped"] += 1
                        processed_files.append(original_path)
                        continue

                    try:
                        if dry_run:
                            action = "Check Move" if output_dir else "Check Rename"
                            logger.info(f"[DRY-RUN] {action}: {original_path} -> {target_path}")
                            preview_paths.add(preview_path)
                        else:
                            move_without_replacing(original_path, target_path)
                    except OSError as error:
                        logger.error(f"Operation failed {original_path}: {error}")
                        stats["failed"] += 1
                        if local_conversion and original_path.is_file() and not original_path.is_symlink():
                            processed_files.append(original_path)
                        continue
                    stats["success"] += 1
                    if convert_image:
                        processed_files.append(target_path)
        else:
            logger.info("[資訊] 所有檔案已符合命名規則，跳過 Rename 步驟。")

        if convert_image and not self.stop_requested:
            images = [path for path in processed_files if path.suffix.upper() in PHOTO_EXTENSIONS]
            if images:
                self._convert_files(images, resize_dir, dry_run, max_long_edge, jpeg_quality, stats, progress_callback)
        return stats

    def _conversion_targets(self, images, resize_dir):
        def filename_key(name):
            return unicodedata.normalize("NFC", name).casefold()

        taken = {filename_key(path.name) for path in resize_dir.iterdir()} if resize_dir.is_dir() else set()
        originals = {filename_key(f"{path.stem}.jpg") for path in images}
        next_number = {}
        for source in sorted(images):
            name = f"{source.stem}.jpg"
            key = filename_key(name)
            if key in taken:
                number = next_number.get(key, 1)
                while True:
                    name = f"{source.stem}_{number:03d}.jpg"
                    number += 1
                    if filename_key(name) not in taken and filename_key(name) not in originals:
                        break
                next_number[key] = number
            taken.add(filename_key(name))
            yield source, resize_dir / name

    def _convert_files(self, images, resize_dir, dry_run, max_long_edge, jpeg_quality, stats, progress_callback):
        total = len(images)
        try:
            if resize_dir.is_symlink():
                raise NotADirectoryError(resize_dir)
            prepare_directory(resize_dir, dry_run)
            targets = list(self._conversion_targets(images, resize_dir))
        except OSError as error:
            logger.error(f"無法使用 resize 資料夾: {error}")
            stats["failed"] += total
            return

        settings = f"{max_long_edge or '原始解析度'}，JPG 品質 {jpeg_quality}"
        if dry_run:
            for index, (source, target) in enumerate(targets, 1):
                if self.stop_requested:
                    break
                logger.info(f"[DRY-RUN 轉檔] {source} -> {target} ({settings})")
                stats["converted"] += 1
                if progress_callback:
                    progress_callback(index, total, f"預覽轉檔: {source.name}")
            return

        worker_count = min(total, (os.cpu_count() or 4) + 1)
        logger.info(f"開始轉檔 {total} 張，使用 {worker_count} 個工作執行緒，輸出至 {resize_dir} ({settings})")
        jobs = iter(targets)
        pending = {}
        completed = 0

        def convert(source, target):
            if self.stop_requested:
                return None
            return self.convert_and_resize_image(source, target, max_long_edge, jpeg_quality)

        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            while pending or not self.stop_requested:
                while len(pending) < worker_count and not self.stop_requested:
                    job = next(jobs, None)
                    if job is None:
                        break
                    pending[executor.submit(convert, *job)] = job
                if not pending:
                    break
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    source, target = pending.pop(future)
                    try:
                        result = future.result()
                    except Exception:
                        logger.exception(f"轉檔異常: {source}")
                        result = False
                    if result is None:
                        continue
                    stats["converted" if result else "failed"] += 1
                    if result:
                        logger.info(f"[轉檔成功] {source} -> {target}")
                    completed += 1
                    if progress_callback:
                        progress_callback(completed, total, f"轉檔中 [{completed}/{total}]: {source.name}")


# --- CLI Entry Point ---

def main():
    parser = argparse.ArgumentParser(description="Batch Media Renaming Tool")
    parser.add_argument('root_path', type=str, help="Root directory to scan")
    parser.add_argument('--recursive', action='store_true', default=True, help="Scan recursively")
    parser.add_argument('--no-recursive', action='store_false', dest='recursive')
    parser.add_argument('--dry-run', action='store_true', help="Preview changes")
    parser.add_argument('--verbose', '-v', action='store_true')
    parser.add_argument('--timezone-offset', type=str, help="Reserved for compatibility. Capture time is used as recorded.")
    parser.add_argument('--ext', nargs='+', help="Limit extensions")
    
    args = parser.parse_args()
    
    # CLI Logging Setup
    if HAVE_RICH:
        custom_theme = Theme({
            "info": "cyan", 
            "warning": "yellow", 
            "error": "bold red", 
            "success": "bold green"
        })
        console = Console(theme=custom_theme)
        logging.basicConfig(
            level=logging.DEBUG if args.verbose else logging.INFO,
            format="%(message)s",
            datefmt="[%X]",
            handlers=[RichHandler(console=console, rich_tracebacks=True, show_path=False)]
        )
    else:
        logging.basicConfig(level=logging.INFO)

    renamer = MediaRenamer()
    
    if not renamer.check_exiftool():
        logging.error("ExifTool not found! Please install it.")
        sys.exit(1)

    root = Path(args.root_path).resolve()
    if not root.is_dir():
        logging.error(f"Not a readable directory path: {root}")
        sys.exit(1)

    options = {
        "recursive": args.recursive,
        "dry_run": args.dry_run,
        "timezone_offset": args.timezone_offset,
        "extensions": args.ext,
    }
    if HAVE_RICH:
        with Progress(
            SpinnerColumn(),
            TextColumn("{task.description}", style="progress.description", markup=False),
            BarColumn(),
            TaskProgressColumn(),
            console=console
        ) as progress:
            task_id = progress.add_task("Initializing...", total=None)
            
            def cli_callback(current, total, message):
                progress.update(task_id, description=message, completed=current, total=total if total > 0 else None)
            
            stats = renamer.run_rename(root, progress_callback=cli_callback, **options)
            
        # Summary
        table = Table(title="Execution Summary", show_header=True, header_style="bold magenta")
        table.add_column("Status", style="dim")
        table.add_column("Count", justify="right")
        table.add_row("[green]Success/Renamed[/green]", str(stats["success"]))
        table.add_row("[yellow]Skipped[/yellow]", str(stats["skipped"]))
        table.add_row("[red]Failed[/red]", str(stats["failed"]))
        console.print(table)
    else:
        # Basic CLI fallback
        def simple_callback(c, t, m):
            if t > 0:
                print(f"[{c}/{t}] {m}")
            else:
                print(f"{m}")
        
        stats = renamer.run_rename(root, progress_callback=simple_callback, **options)
        print(f"Done. Stats: {stats}")

if __name__ == "__main__":
    main()
