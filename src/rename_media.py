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

# --- Constants ---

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
    """Core logic for scanning, metadata extraction, and renaming."""

    def __init__(self):
        self.stop_requested = False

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

    def run_rename(self, 
                   root_path: Path, 
                   recursive: bool = True, 
                   dry_run: bool = False, 
                   timezone_offset: str = None,
                   extensions: List[str] = None,
                   output_dir: Optional[Path] = None,
                   progress_callback: Callable = None) -> Dict[str, int]:
        """
        Execute the renaming process using a 2-pass approach:
        1. Calculate target base names for ALL files.
        2. Resolve collisions (group by base name) and assign final names.
        """
        
        stats = {"success": 0, "skipped": 0, "failed": 0}
        
        # 1. Scan
        if progress_callback: progress_callback(0, 0, "Scanning files...")
        files = self.get_files(root_path, recursive, extensions)
        total = len(files)
        
        if total == 0:
            return stats

        # 2. Metadata extraction
        if progress_callback: progress_callback(0, total, f"Extracting Metadata for {total} files...")
        meta_db = self.get_metadata_batch(files, batch_size=50, progress_callback=progress_callback)
        
        # 3. Group files by Base Name
        # Map: base_name -> list of (original_path, sort_key, extension)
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
            
            # Sort Key: SubSec > FileModifyDate > Original Name
            # Try to get sub-second time for precise sorting
            subsec = str(meta.get('SubSecTimeOriginal', '0'))
            # Normalize subsec to integer for sorting
            try:
                subsec_int = int(re.sub(r'[^\d]', '', subsec)[:9]) 
            except:
                subsec_int = 0
            
            filesize = fpath.stat().st_size
            
            # Context for this file
            file_ctx = {
                'path': fpath,
                'ext': fpath.suffix,
                'subsec': subsec_int,
                'filename': fpath.name # Secondary sort
            }
            
            # Group by (Base Name, Extension) to allow independent numbering for different formats
            # e.g. IMG_001.JPG and IMG_001.NEF should both start at 001 if they are the first of their kind
            group_key = (base_name, fpath.suffix.lower())
            
            if group_key not in groups:
                groups[group_key] = []
            groups[group_key].append(file_ctx)

        # 4. Resolve Collisions & Execute
        total_groups = len(groups)
        processed_count = 0
        
        # Ensure output dir exists if specified
        if output_dir and not dry_run:
            try:
                output_dir.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                logger.error(f"Failed to create output directory: {e}")
                return stats

        sorted_groups = sorted(groups.items()) # Process groups in alphabetical order of base name

        for (base_name, group_ext), file_list in sorted_groups:
            if self.stop_requested: break
            
            # Sort files within the group
            # Sort by Subsec (asc), then Original Filename (asc)
            file_list.sort(key=lambda x: (x['subsec'], x['filename']))
            
            count = len(file_list)
            
            for index, ctx in enumerate(file_list):
                original_path = ctx['path']
                ext = ctx['ext'] # Use original case extension
                
                # Naming Logic:
                # If group size > 1, ALL files get sequence number: _001, _002...
                # If group size == 1, No sequence number.
                
                if count > 1:
                    seq = index + 1
                    final_name = f"{base_name}_{seq:03d}{ext}"
                else:
                    final_name = f"{base_name}{ext}"
                    
                # Determine Target
                target_parent = output_dir if output_dir else original_path.parent
                target_path = target_parent / final_name
                
                # Check for existing target (Safety check)
                # If target exists and it's NOT the source file, we might have a collision with a pre-existing file
                # In overwrite mode (run_rename usually implies reorganization), we might overwrite or skip.
                # Here we skip to be safe if target exists and isn't self.
                
                if target_path.exists() and target_path.resolve() != original_path.resolve():
                    # Edge case: The target filename is already taken by a file NOT in our current processing list?
                    # Or handled in a previous pass?
                    # To be super safe, if collision happens, generate a unique suffix.
                    # But since we are generating unique sequences for this timestamp, collision means
                    # either a file from another batch (unlikely with same timestamp) or pre-existing trash.
                    # Let's verify if we need to bump the sequence.
                    
                    # Simple safety:
                    if not dry_run:
                        logger.warning(f"Target exists, skipping: {target_path.name}")
                        stats["failed"] += 1
                        continue

                processed_count += 1
                if progress_callback:
                    progress_callback(processed_count, total, f"Renaming {original_path.name} -> {final_name}")

                if target_path.name == original_path.name and target_path.parent == original_path.parent:
                    stats["skipped"] += 1
                else:
                    if dry_run:
                        action = "Check Copy" if output_dir else "Check Rename"
                        logger.info(f"[DRY-RUN] {action}: {original_path.name} -> {target_path.name}")
                        stats["success"] += 1
                    else:
                        try:
                            if output_dir:
                                shutil.move(str(original_path), str(target_path))
                            else:
                                os.rename(original_path, target_path)
                            stats["success"] += 1
                        except OSError as e:
                            logger.error(f"Operation failed {original_path.name}: {e}")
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
