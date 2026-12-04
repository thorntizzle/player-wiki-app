"""Low-level POSIX file locking for already opened lock files."""

from typing import BinaryIO


def try_posix_file_lock(lock_file: BinaryIO, *, shared: bool) -> None:
    import fcntl

    operation = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
    fcntl.flock(lock_file.fileno(), operation | fcntl.LOCK_NB)


def release_posix_file_lock(lock_file: BinaryIO) -> None:
    import fcntl

    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
