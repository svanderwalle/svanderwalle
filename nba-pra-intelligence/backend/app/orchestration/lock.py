"""One heavy job at a time across the web process, the scheduler and the CLI."""
from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager

from ..config import get_settings


class Busy(Exception):
    pass


@contextmanager
def job_lock(name: str = "job") -> Iterator[None]:
    """OS-level lock, so a crashed process can never leave it held."""
    f = open(get_settings().data_dir / f"{name}.lock", "a+b")  # noqa: SIM115
    try:
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Busy("Another job is running. Try again when it finishes.") from None
        yield
    finally:
        f.close()
