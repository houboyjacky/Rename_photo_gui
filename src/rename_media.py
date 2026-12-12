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
import unicodedata
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import List, Dict, Optional, Callable

if __package__:
    from .media_filesystem import move_without_replacing, prepare_directory
else:
    from media_filesystem import move_without_replacing, prepare_directory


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


DATE_TAGS = [
    'SubSecTimeOriginal',
    'DateTimeOriginal',
    'CreateDate',
    'MediaCreateDate',
    'TrackCreateDate',
    'FileModifyDate'
]

# --- Core Logic Class ---

class MediaRenamer:
    """Core logic for scanning, metadata extraction, renaming, and image conversion."""

    def __init__(self):
        self.stop_requested = False

    @staticmethod
    def is_already_renamed(filename_or_path) -> bool:
        """Check if file stem already conforms to MODEL_YYYYMMDD_HHMMSS(_XXX) rule."""
        stem = Path(filename_or_path).stem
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
            with Image.open(src_path) as source:
                # ImageOps returns a full copy even when there's no rotation.
                needs_rotation = source.getexif().get(274, 1) in range(2, 9)
                img = ImageOps.exif_transpose(source) if needs_rotation else source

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
            if os.path.exists(exiftool_path):
                return ['perl', exiftool_path]
        
        if shutil.which('exiftool'):
            return ['exiftool']
        return []

    def check_exiftool(self) -> bool:
        """Verify ExifTool availability."""
        return bool(self.get_exiftool_cmd())


    def get_files(self, root_path: Path, recursive: bool, extensions: Optional[List[str]] = None) -> List[Path]:
        """Scan directories for regular media files without following entry symlinks."""
        files = []
        valid_exts = {f".{ext.upper().lstrip('.')}" for ext in (extensions or SUPPORTED_EXTENSIONS)}
        root_path = Path(root_path)
        directories = [root_path]
        while directories and not self.stop_requested:
            directory = directories.pop()
            try:
                with os.scandir(directory) as entries:
                    for item in entries:
                        if self.stop_requested:
                            return files
                        if item.name.startswith('.'):
                            continue
                        if recursive and item.is_dir(follow_symlinks=False):
                            directories.append(Path(item.path))
                        elif Path(item.name).suffix.upper() in valid_exts and item.is_file(follow_symlinks=False):
                            files.append(Path(item.path))
            except OSError as error:
                if directory == root_path:
                    raise
                logger.warning(f"Cannot scan {directory}: {error}")
        return files

    def get_metadata_batch(self, files: List[Path], batch_size: int = 50, progress_callback: Optional[Callable] = None) -> Dict[str, Dict]:
        """Batch retrieve metadata using ExifTool."""
        metadata_map = {}
        total = len(files)
        base_cmd = self.get_exiftool_cmd()
        
        if not base_cmd:
            return {}

        processed = 0
        for i in range(0, total, batch_size):
            if self.stop_requested: break
            
            batch = files[i : i + batch_size]
            batch_paths = [str(f) for f in batch]
            # Add -n for numeric output (prevents date formatting issues), -j for JSON
            cmd = base_cmd + ['-j', '-n'] + batch_paths
            
            try:
                # Disable window creation on Windows
                startupinfo = None
                if os.name == 'nt':
                     startupinfo = subprocess.STARTUPINFO()
                     startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

                result = subprocess.run(
                    cmd, 
                    capture_output=True, 
                    text=True, 
                    check=False,
                    startupinfo=startupinfo
                )
                
                if result.stdout.strip():
                    try:
                        meta_list = json.loads(result.stdout)
                        for entry in meta_list:
                            source_file = entry.get('SourceFile')
                            if source_file:
                                abs_path = str(Path(source_file).resolve())
                                metadata_map[abs_path] = entry
                    except json.JSONDecodeError:
                        pass
            except Exception as e:
                logger.error(f"Exiftool batch failed: {e}")
            
            processed += len(batch)
            if progress_callback:
                progress_callback(processed, total, "Extracting Metadata...")
                
        return metadata_map

    def parse_date(self, meta: Dict, timezone_offset: Optional[str] = None) -> Optional[str]:
        """Parse the best available date from metadata."""
        date_val = None
        for tag in DATE_TAGS:
            if tag == 'SubSecTimeOriginal': continue # Handled separately for sorting
            if tag in meta and meta[tag]:
                date_val = str(meta[tag]).strip()
                break
        
        if not date_val: return None

        # Clean string: keep digits, :, +, -, space
        cleaned_val = re.sub(r'[^\d:+\- ]', '', date_val)
        formats = ["%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"]
        
        dt_obj = None
        for fmt in formats:
            try:
                if len(cleaned_val) >= 19:
                     dt_obj = datetime.strptime(cleaned_val[:19], fmt)
                     break
            except ValueError:
                continue
                
        # Fallback for "YYYYMMDDHHMMSS"
        if not dt_obj and len(cleaned_val) >= 14:
            try: 
                 dt_obj = datetime.strptime(cleaned_val[:14], "%Y%m%d%H%M%S")
            except ValueError: pass

        if not dt_obj: return None
        return dt_obj.strftime("%Y%m%d_%H%M%S")

    def get_model_name(self, meta: Dict) -> str:
        """Extract and sanitize device model name."""
        def sanitize(s):
            if not s: return "UnknownModel"
            # Allow A-Z, a-z, 0-9, -, _
            c = re.sub(r'[^A-Za-z0-9_-]', '_', s)
            c = re.sub(r'_+', '_', c).strip('_')
            return c[:32] if c else "UnknownModel"

        model = str(meta.get('Model', '')).strip()
        if not model: model = str(meta.get('CameraModelName', '')).strip()
        if not model:
            make = str(meta.get('Make', '')).strip()
            mod = str(meta.get('Model', '')).strip()
            if make or mod: model = f"{make}_{mod}"
            
        return sanitize(model)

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
        resize_dir = (output_dir or root_path) / "resize"
        
        # 1. Scan
        if progress_callback:
            progress_callback(0, 0, "Scanning files...")
        files = self.get_files(root_path, recursive, extensions)
        if recursive:
            excluded = {path for path in (output_dir, resize_dir) if path and root_path in path.parents}
            files = [path for path in files if excluded.isdisjoint(path.parents)]
        if self.stop_requested or not files:
            return stats

        processed_files = []
        pending_renames = []
        for path in files:
            if self.is_already_renamed(path):
                processed_files.append(path)
            else:
                pending_renames.append(path)
        stats["skipped"] = len(processed_files)
        local_conversion = convert_image and (output_dir is None or output_dir == root_path)

        total = len(pending_renames)
        if total:
            # 2. Metadata extraction
            if progress_callback:
                progress_callback(0, total, f"Extracting Metadata for {total} files...")
            meta_db = self.get_metadata_batch(pending_renames, batch_size=50, progress_callback=progress_callback)
            
            # 3. Group files by Base Name
            groups = {} 

            if progress_callback:
                progress_callback(0, total, "Analyzing dates and grouping...")

            for fpath in pending_renames:
                if self.stop_requested:
                    break
                
                fpath_abs = str(fpath.resolve())
                meta = meta_db.get(fpath_abs)
                
                if not meta:
                    logger.warning(f"No metadata: {fpath.name}")
                    stats["failed"] += 1
                    if local_conversion:
                        processed_files.append(fpath)
                    continue

                # Date determination
                date_str = self.parse_date(meta, timezone_offset)
                
                # Fallback to FileModifyDate
                if not date_str and 'FileModifyDate' in meta:
                     raw = str(meta['FileModifyDate'])
                     clean = re.sub(r'[^\d]', '', raw)[:14]
                     if len(clean) >= 14:
                         date_str = f"{clean[:8]}_{clean[8:]}"

                if not date_str:
                    logger.error(f"No date found: {fpath.name}")
                    stats["failed"] += 1
                    if local_conversion:
                        processed_files.append(fpath)
                    continue

                # Model Name
                model_name = self.get_model_name(meta)
                base_name = f"{model_name}_{date_str}"
                
                # Sort Key
                subsec = str(meta.get('SubSecTimeOriginal', '0'))
                try:
                    subsec_int = int(re.sub(r'[^\d]', '', subsec)[:9]) 
                except:
                    subsec_int = 0
                
                file_ctx = {
                    'path': fpath,
                    'ext': fpath.suffix,
                    'subsec': subsec_int,
                    'filename': fpath.name
                }
                
                group_key = (base_name, fpath.suffix.lower())
                
                if group_key not in groups:
                    groups[group_key] = []
                groups[group_key].append(file_ctx)

            # 4. Resolve Collisions & Execute
            processed_count = 0
            
            # Ensure output_dir exists if specified and not dry_run
            if self.stop_requested:
                return stats
            if output_dir and groups:
                try:
                    prepare_directory(output_dir, dry_run)
                except OSError as e:
                    logger.error(f"Cannot use output directory {output_dir}: {e}")
                    stats["failed"] += sum(len(group) for group in groups.values())
                    return stats

            sorted_groups = sorted(groups.items())

            for (base_name, _), file_list in sorted_groups:
                if self.stop_requested:
                    break
                
                file_list.sort(key=lambda x: (x['subsec'], x['filename']))
                count = len(file_list)
                
                for index, ctx in enumerate(file_list):
                    if self.stop_requested:
                        break
                    original_path = ctx['path']
                    ext = ctx['ext']
                    
                    if count > 1:
                        seq = index + 1
                        final_name = f"{base_name}_{seq:03d}{ext}"
                    else:
                        final_name = f"{base_name}{ext}"
                        
                    target_parent = output_dir if output_dir else original_path.parent
                    target_path = target_parent / final_name
                    
                    same_path = target_path == original_path
                    if not same_path and os.path.lexists(target_path):
                        logger.warning(f"Target exists, skipping: {target_path}")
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
                    else:
                        if dry_run:
                            action = "Check Move" if output_dir else "Check Rename"
                            logger.info(f"[DRY-RUN] {action}: {original_path.name} -> {target_path.name}")
                            stats["success"] += 1
                            processed_files.append(target_path)
                        else:
                            try:
                                move_without_replacing(original_path, target_path)
                                stats["success"] += 1
                                processed_files.append(target_path)
                            except OSError as e:
                                logger.error(f"Operation failed {original_path.name}: {e}")
                                stats["failed"] += 1
                                if local_conversion and original_path.is_file() and not original_path.is_symlink():
                                    processed_files.append(original_path)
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
    parser.add_argument('--timezone-offset', type=str, help="Force time offset")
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
            handlers=[RichHandler(console=console, rich_tracebacks=True, show_path=False, markup=True)]
        )
    else:
        logging.basicConfig(level=logging.INFO)

    renamer = MediaRenamer()
    
    if not renamer.check_exiftool():
        logging.error("ExifTool not found! Please install it.")
        sys.exit(1)

    root = Path(args.root_path).resolve()
    if not root.exists():
        logging.error(f"Path not found: {root}")
        sys.exit(1)

    # CLI Progress Wrapper
    if HAVE_RICH:
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=console
        ) as progress:
            task_id = progress.add_task("Initializing...", total=None)
            
            def cli_callback(current, total, message):
                progress.update(task_id, description=message, completed=current, total=total if total > 0 else None)
            
            stats = renamer.run_rename(
                root, 
                args.recursive, 
                args.dry_run, 
                args.timezone_offset, 
                args.ext,
                progress_callback=cli_callback
            )
            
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
        
        stats = renamer.run_rename(
            root, args.recursive, args.dry_run, 
            args.timezone_offset, args.ext, simple_callback
        )
        print(f"Done. Stats: {stats}")

if __name__ == "__main__":
    main()
