"""Argument parsing and terminal output, loaded only by the CLI."""

import argparse
import logging
import sys
from pathlib import Path


def run_cli(renamer, use_rich):
    parser = argparse.ArgumentParser(description="Batch Media Renaming Tool")
    parser.add_argument('root_path', type=str, help="Root directory to scan")
    parser.add_argument('--recursive', action='store_true', default=True, help="Scan recursively")
    parser.add_argument('--no-recursive', action='store_false', dest='recursive')
    parser.add_argument('--dry-run', action='store_true', help="Preview changes")
    parser.add_argument('--verbose', '-v', action='store_true')
    parser.add_argument('--timezone-offset', type=str, help="Reserved for compatibility. Capture time is used as recorded.")
    parser.add_argument('--ext', nargs='+', help="Limit extensions")

    args = parser.parse_args()

    if use_rich:
        try:
            from rich.console import Console
            from rich.logging import RichHandler
            from rich.progress import BarColumn, Progress, SpinnerColumn, TaskProgressColumn, TextColumn
            from rich.table import Table
            from rich.theme import Theme
        except ImportError:
            use_rich = False

    if use_rich:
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
    if use_rich:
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
        for key, label in (
            ("success", "[green]Success/Renamed[/green]"),
            ("skipped", "[yellow]Skipped[/yellow]"),
            ("failed", "[red]Failed[/red]"),
        ):
            table.add_row(label, str(stats[key]))
        console.print(table)
    else:
        # Basic CLI fallback
        def simple_callback(c, t, m):
            print(f"[{c}/{t}] {m}" if t > 0 else m)

        stats = renamer.run_rename(root, progress_callback=simple_callback, **options)
        print(f"Done. Stats: {stats}")
