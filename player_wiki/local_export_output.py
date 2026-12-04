"""Publish a verified local export directory with a single no-clobber move."""

from contextlib import contextmanager
import ctypes
import errno
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unicodedata import normalize

from .runtime_lease import active_restore_journal_path, runtime_state_lock_path

_AT_FDCWD = -100
_RENAME_NOREPLACE = 1
_RENAME_EXCL = 4


def _paths_overlap(first: Path, second: Path) -> bool:
    # Case and Unicode normalization aliases can be equivalent on the
    # destination filesystem even when the host's Path comparison differs.
    length = min(len(first.parts), len(second.parts))
    return all(normalize("NFC", left).casefold() == normalize("NFC", right).casefold()
               for left, right in zip(first.parts[:length], second.parts[:length]))


def database_export_input_paths(database: Path) -> tuple[Path, ...]:
    """Return the database and the file names reserved for its companions."""
    return (
        database, *(Path(f"{database}{suffix}") for suffix in ("-journal", "-wal", "-shm", ".migration.lock")),
        runtime_state_lock_path(database), active_restore_journal_path(database),
    )


def export_destination(
    path: Path, *, database: Path | None = None, source_roots: tuple[Path, ...] = (),
) -> Path:
    # Resolve the parent, keeping an existing leaf symlink a collision.
    path = Path(path).absolute()
    if os.name == "nt" and any(
        part != ".." and (part.endswith((".", " ")) or ":" in part)
        for part in path.parts[1:]
    ):
        raise ValueError("The export destination contains an ambiguous Windows path component.")
    destination = path.parent.resolve() / path.name
    for root in source_roots:
        if any(_paths_overlap(candidate, protected)
               for candidate in (path, destination) for protected in (root.absolute(), root.resolve())):
            raise ValueError("The export destination overlaps campaign source storage.")
    if database is not None:
        source = Path(database).resolve()
        for storage in database_export_input_paths(source):
            resolved = storage.resolve()
            if _paths_overlap(destination, storage) or _paths_overlap(destination, resolved):
                raise ValueError("The export destination overlaps database storage or a database companion path.")

    try:
        destination.lstat()
    except FileNotFoundError:
        pass
    else:
        raise FileExistsError("The export destination already exists.")
    for parent in destination.parents:
        if parent.exists():
            if not parent.is_dir():
                raise NotADirectoryError("The export destination has a non-directory parent.")
            break
    return destination


def _no_clobber_move():
    if os.name == "nt":
        return os.rename
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform.startswith("linux"):
        rename = getattr(libc, "renameat2", None)
        if rename is not None:
            rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
            rename.restype = ctypes.c_int

            def move(stage, destination):
                return rename(_AT_FDCWD, os.fsencode(stage), _AT_FDCWD,
                              os.fsencode(destination), _RENAME_NOREPLACE)
        else:
            move = None
    elif sys.platform == "darwin":
        rename = getattr(libc, "renamex_np", None)
        if rename is not None:
            rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
            rename.restype = ctypes.c_int

            def move(stage, destination):
                return rename(os.fsencode(stage), os.fsencode(destination), _RENAME_EXCL)
        else:
            move = None
    else:
        move = None
    if move is None:
        raise OSError("Local exports require an atomic no-clobber directory move.")

    def publish(stage, destination):
        if move(stage, destination) == 0:
            return
        error = ctypes.get_errno()
        if error in (errno.EEXIST, errno.ENOTEMPTY):
            raise FileExistsError("The export destination was claimed concurrently.")
        raise OSError(error, os.strerror(error))

    return publish


@contextmanager
def staged_export(
    destination: Path, *, directory: bool = True,
    database: Path | None = None, source_roots: tuple[Path, ...] = (),
):
    destination = export_destination(destination, database=database, source_roots=source_roots)
    move = _no_clobber_move()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".cpw-export-", dir=destination.parent) as work:
        stage = Path(work) / "package"
        if directory:
            stage.mkdir(mode=0o700)
        yield stage
        if database is not None or source_roots:
            current = export_destination(destination, database=database, source_roots=source_roots)
            if current != destination:
                raise ValueError("The export destination changed during staging.")
        move(stage, destination)

