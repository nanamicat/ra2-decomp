# SPDX-License-Identifier: MIT
"""Serialise journal imports and landing while the tables themselves are replaced."""
from contextlib import contextmanager
import os


@contextmanager
def table_lock(directory):
    if os.name == "nt":
        import msvcrt

        # Windows cannot open the directory with os.open. Lock a stable
        # byte range instead. Closing the handle releases the lock.
        with (directory / ".tables.lock").open("a+b") as lock:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            yield
    else:
        import fcntl

        lock = os.open(directory, os.O_RDONLY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield
        finally:
            os.close(lock)
