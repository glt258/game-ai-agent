"""Shared safe file replacement for the existing local Canon resources."""

from __future__ import annotations

import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from typing import Iterator


class CanonResourceWriteConflictError(RuntimeError):
    """Raised when a Canon file changed after a writer read its source bytes."""


_LOCKS_GUARD = RLock()
_PATH_LOCKS: dict[str, RLock] = {}


@contextmanager
def canon_resource_lock(path: Path) -> Iterator[None]:
    """Serialize Canon replacement and source-version checks within this process."""

    lock_key = os.path.normcase(str(path.resolve()))
    with _LOCKS_GUARD:
        path_lock = _PATH_LOCKS.setdefault(lock_key, RLock())
    with path_lock:
        yield


def atomic_write_canon_resource(
    path: Path,
    payload: bytes,
    *,
    expected_original: bytes | None = None,
) -> None:
    """Atomically replace one Canon file only if its captured bytes are current."""

    temporary_path: Path | None = None
    with canon_resource_lock(path):
        if expected_original is not None and path.read_bytes() != expected_original:
            raise CanonResourceWriteConflictError(
                "The Canon file changed after the update was prepared."
            )
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
                temporary_path = Path(handle.name)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_path, path)
        except OSError:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
            raise


__all__ = [
    "CanonResourceWriteConflictError",
    "atomic_write_canon_resource",
    "canon_resource_lock",
]
