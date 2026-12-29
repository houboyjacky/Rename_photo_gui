"""Publish media files without replacing an existing destination."""

import errno
import os
import shutil
import stat
import sys
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Optional

if sys.platform == "darwin":
    import ctypes

    # sys/stdio.h and copyfile.h.
    RENAME_EXCL = 0x00000004
    COPYFILE_ALL = 0x0000000F
    # sys/unistd.h. Python's pathconf_names does not expose this Darwin selector.
    PC_CASE_SENSITIVE = 11
    _libsystem = ctypes.CDLL(None, use_errno=True)
    _rename_native = _libsystem.renamex_np
    _rename_native.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
    _rename_native.restype = ctypes.c_int
    _copy_native = _libsystem.fcopyfile
    _copy_native.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32)
    _copy_native.restype = ctypes.c_int


def prepare_directory(directory: Path, dry_run: bool) -> None:
    """Create a directory, or check existing path components during a preview."""
    if not dry_run:
        directory.mkdir(parents=True, exist_ok=True)
        return
    for parent in (directory, *directory.parents):
        if os.path.lexists(parent):
            if not parent.is_dir():
                raise NotADirectoryError(parent)
            return


def volume_ignores_case(directory: Path) -> bool:
    """Query the target volume without creating a file during a preview."""
    if sys.platform != "darwin":
        return os.path.normcase("A") == os.path.normcase("a")

    for candidate in (directory, *directory.parents):
        try:
            return os.pathconf(candidate, PC_CASE_SENSITIVE) == 0
        except FileNotFoundError:
            continue
        except OSError:
            break
    # Keep names distinct if the volume does not report its behavior.
    return False


def _directory_identity(directory: Path):
    try:
        info = directory.lstat()
    except OSError:
        return None
    if stat.S_ISDIR(info.st_mode) and info.st_ino:
        return info.st_dev, info.st_ino
    return None


def output_matcher(root: Path, *directories):
    """Match a directory by spelling or volume identity before opening it."""
    paths = {path for path in directories if path is not None and path != root}
    ids = {_directory_identity(path) for path in paths}
    ids.difference_update((None, _directory_identity(root)))

    def matches(directory):
        return directory in paths or (bool(ids) and _directory_identity(directory) in ids)

    return matches


def exclude_output_files(files, root: Path, *directories):
    """Filter an existing file list with the same rules as the recursive scanner."""
    matches = lru_cache(maxsize=None)(output_matcher(root, *directories))

    def inside_output(path):
        for parent in path.parents:
            if parent == root:
                break
            if matches(parent):
                return True
        return False

    return [path for path in files if not inside_output(path)]


def _rename_exclusive(source: Path, target: Path) -> None:
    if sys.platform == "darwin":
        if _rename_native(os.fsencode(source), os.fsencode(target), RENAME_EXCL):
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), str(target))
    elif os.name == "nt":
        # Windows os.rename already fails when the target exists.
        os.rename(source, target)
    else:
        os.link(source, target, follow_symlinks=False)
        source.unlink()


def _copy_contents(reader, writer) -> None:
    if sys.platform == "darwin":
        # Preserve resource forks, Finder attributes and ACLs as well as data.
        if _copy_native(reader.fileno(), writer.fileno(), None, COPYFILE_ALL):
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
    else:
        shutil.copyfileobj(reader, writer)


@contextmanager
def open_regular(source: Path):
    """Validate the opened descriptor, even if a scan entry was replaced."""
    def opener(path, flags):
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        return os.open(path, flags)

    if not hasattr(os, "O_NOFOLLOW") and source.is_symlink():
        raise OSError(f"Not a regular file: {source}")
    with open(source, "rb", opener=opener) as reader:
        if not stat.S_ISREG(os.fstat(reader.fileno()).st_mode):
            raise OSError(f"Not a regular file: {source}")
        yield reader


def _copy_exclusive(source: Path, target: Path) -> os.stat_result:
    """Copy to a newly created file, leaving an existing target alone."""
    created = None
    try:
        with open_regular(source) as reader:
            with target.open("xb") as writer:
                created = os.fstat(writer.fileno())
                _copy_contents(reader, writer)
                copied = os.fstat(writer.fileno()) if sys.platform == "darwin" else created
        if sys.platform != "darwin":
            shutil.copystat(source, target)
        return copied
    except BaseException:
        if created is not None:
            try:
                if os.path.samestat(created, target.lstat()):
                    target.unlink()
            except FileNotFoundError:
                pass
        raise


def _check_source_unchanged(source: Path, original: os.stat_result) -> None:
    current = source.lstat()
    if not os.path.samestat(original, current) or (
        original.st_size, original.st_mtime_ns, original.st_ctime_ns
    ) != (current.st_size, current.st_mtime_ns, current.st_ctime_ns):
        raise OSError(f"Source changed during copy and was not removed: {source}")


def _rename_or_copy(source: Path, target: Path) -> Optional[os.stat_result]:
    """Return the new file identity only when publishing required a copy."""
    try:
        _rename_exclusive(source, target)
    except OSError as error:
        if error.errno not in {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS}:
            raise
        return _copy_exclusive(source, target)
    return None


def move_without_replacing(source: Path, target: Path) -> None:
    """Move a regular file, keeping the source if publishing the copy fails."""
    original = source.lstat()
    if not stat.S_ISREG(original.st_mode):
        raise OSError(f"Not a regular file: {source}")

    try:
        copied = _rename_or_copy(source, target)
        if copied is None:
            return
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        # Finish copying on the target volume before publishing the filename.
        with TemporaryDirectory(prefix=".rename-media-", dir=target.parent) as staging:
            staged = Path(staging) / "media"
            staged_info = _copy_exclusive(source, staged)
            _check_source_unchanged(source, original)
            copied = _rename_or_copy(staged, target) or staged_info
    published = target.lstat()
    # Darwin fcopyfile preserves mtime. Elsewhere copystat updates it after close.
    if (
        not os.path.samestat(copied, published)
        or published.st_size != original.st_size
        or (sys.platform == "darwin" and published.st_mtime_ns != copied.st_mtime_ns)
    ):
        raise OSError(f"Published copy changed, keeping source: {source}")
    _check_source_unchanged(source, original)
    source.unlink()
