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
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Optional, Callable
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

if __package__:
    from .media_filesystem import move_without_replacing
else:
    from media_filesystem import move_without_replacing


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
        return bool(re.match(r'^[A-Za-z0-9_-]+_\d{8}_\d{6}(_\d{3})?$', stem))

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
            with Image.open(src_path) as img:
                # Auto-rotate image according to EXIF Orientation tag
                img = ImageOps.exif_transpose(img)

                # Preserve EXIF metadata if present
                exif_data = img.info.get('exif')

                w, h = img.size
                long_edge = max(w, h)

                if max_long_edge and max_long_edge > 0 and long_edge > max_long_edge:
                    scale = max_long_edge / float(long_edge)
                    new_w = max(1, int(round(w * scale)))
                    new_h = max(1, int(round(h * scale)))
                    # Use LANCZOS for optimal photo downscaling quality
                    resample_filter = getattr(getattr(Image, 'Resampling', Image), 'LANCZOS', Image.LANCZOS)
                    img = img.resize((new_w, new_h), resample_filter)

                # Convert non-RGB modes to RGB for JPEG saving
                if img.mode in ("RGBA", "P", "LA", "1", "CMYK"):
                    img = img.convert("RGB")

                dst_path.parent.mkdir(parents=True, exist_ok=True)

                save_kwargs = {'quality': max(1, min(100, quality)), 'optimize': True}
                if exif_data:
                    save_kwargs['exif'] = exif_data

                img.save(dst_path, 'JPEG', **save_kwargs)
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
        """Scan directory for supported media files."""
        files = []
        valid_exts = set(ext.upper() for ext in (extensions or SUPPORTED_EXTENSIONS))
        valid_exts = {ext if ext.startswith('.') else f'.{ext}' for ext in valid_exts}

        try:
            if recursive:
                for root, dirs, filenames in os.walk(root_path):
                    dirs[:] = [d for d in dirs if not d.startswith('.')] # Skip hidden dirs
                    for name in filenames:
                        if name.startswith('.'): continue
                        p = Path(root) / name
                        if p.suffix.upper() in valid_exts:
                            files.append(p)
            else:
                for item in root_path.iterdir():
                    if item.is_file() and not item.name.startswith('.') and item.suffix.upper() in valid_exts:
                        files.append(item)
        except Exception as e:
            logger.error(f"Error scanning directory: {e}")
            raise e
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
        
        # 1. Scan
        if progress_callback: progress_callback(0, 0, "Scanning files...")
        files = self.get_files(root_path, recursive, extensions)
        total = len(files)
        
        if total == 0:
            return stats

        # Check if ALL files already conform to the naming rule
        all_renamed = all(self.is_already_renamed(f) for f in files)
        processed_files = []

        if all_renamed:
            logger.info("[資訊] 所有檔案已符合命名規則，跳過 Rename 步驟。")
            stats["skipped"] = total
            processed_files = files
        else:
            # 2. Metadata extraction
            if progress_callback: progress_callback(0, total, f"Extracting Metadata for {total} files...")
            meta_db = self.get_metadata_batch(files, batch_size=50, progress_callback=progress_callback)
            
            # 3. Group files by Base Name
            groups = {} 

            if progress_callback: progress_callback(0, total, "Analyzing dates and grouping...")

            for i, fpath in enumerate(files):
                if self.stop_requested: break
                
                fpath_abs = str(fpath.resolve())
                meta = meta_db.get(fpath_abs)
                
                if not meta:
                    logger.warning(f"No metadata: {fpath.name}")
                    stats["failed"] += 1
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
                    if dry_run:
                        for parent in (output_dir, *output_dir.parents):
                            if os.path.lexists(parent):
                                if not parent.is_dir():
                                    raise NotADirectoryError(parent)
                                break
                    else:
                        output_dir.mkdir(parents=True, exist_ok=True)
                except OSError as e:
                    logger.error(f"Cannot use output directory {output_dir}: {e}")
                    stats["failed"] += sum(len(group) for group in groups.values())
                    return stats

            sorted_groups = sorted(groups.items())

            for (base_name, _), file_list in sorted_groups:
                if self.stop_requested: break
                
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

        # 5. Image Conversion Pass (Multi-threaded Parallel Resizing: CPU Cores + 1)
        if convert_image and not self.stop_requested:
            photo_exts = {'.JPG', '.JPEG', '.PNG', '.HEIC', '.NEF', '.NRW', '.RAF', '.ARW', '.CR2', '.CR3', '.DNG'}
            
            dest_dir = output_dir if output_dir else root_path
            resize_dir = dest_dir / "resize"
            
            files_to_convert = []
            if not dry_run and dest_dir.exists():
                for item in dest_dir.iterdir():
                    if item.is_file() and not item.name.startswith('.') and item.suffix.upper() in photo_exts:
                        files_to_convert.append(item)
            else:
                files_to_convert = [f for f in processed_files if f.suffix.upper() in photo_exts]

            conv_total = len(files_to_convert)
            if conv_total > 0:
                cpu_cores = os.cpu_count() or 4
                max_workers = cpu_cores + 1
                logger.info(f"開始圖片轉檔/縮圖 (共 {conv_total} 張，CPU 核心數: {cpu_cores}，使用 {max_workers} 執行緒多核心平行處理，輸出至 {resize_dir.name}/)...")
                
                if not dry_run:
                    try:
                        resize_dir.mkdir(parents=True, exist_ok=True)
                    except Exception as e:
                        logger.error(f"無法建立 resize 資料夾: {e}")
                        stats["failed"] += conv_total
                        return stats

                lock = threading.Lock()
                completed_count = 0

                def convert_worker(src_img: Path) -> bool:
                    if self.stop_requested:
                        return False
                    dst_img = resize_dir / f"{src_img.stem}.jpg"
                    res_desc = f"{max_long_edge}px" if max_long_edge else "原始解析度"
                    
                    if dry_run:
                        logger.info(f"[DRY-RUN 轉檔] {src_img.name} -> resize/{dst_img.name} (解析度: {res_desc}, 品質: {jpeg_quality})")
                        return True
                    else:
                        success = self.convert_and_resize_image(
                            src_img, 
                            dst_img, 
                            max_long_edge=max_long_edge, 
                            quality=jpeg_quality
                        )
                        if success:
                            logger.info(f"[轉檔成功] {src_img.name} -> resize/{dst_img.name} (解析度: {res_desc}, 品質: {jpeg_quality})")
                            return True
                        else:
                            logger.error(f"[轉檔失敗] {src_img.name}")
                            return False

                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    futures = {executor.submit(convert_worker, img): img for img in files_to_convert}
                    for future in as_completed(futures):
                        if self.stop_requested:
                            executor.shutdown(wait=False, cancel_futures=True)
                            break
                        src_img = futures[future]
                        try:
                            is_success = future.result()
                            with lock:
                                completed_count += 1
                                if is_success:
                                    stats["converted"] += 1
                                else:
                                    stats["failed"] += 1
                                if progress_callback:
                                    progress_callback(completed_count, conv_total, f"轉檔中 [{completed_count}/{conv_total}]: {src_img.name}")
                        except Exception as e:
                            logger.error(f"[轉檔異常] {src_img.name}: {e}")
                            with lock:
                                completed_count += 1
                                stats["failed"] += 1



        return stats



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
