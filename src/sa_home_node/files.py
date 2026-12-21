from __future__ import annotations

import contextlib
import errno
import os
import tempfile
from pathlib import Path

_IGNORED_DIR_FSYNC_ERRNOS = frozenset({errno.EINVAL, errno.EBADF, errno.EROFS})


def _fsync_dir(directory: Path) -> None:
    flags = getattr(os, "O_DIRECTORY", None)
    if flags is None:
        return
    o_rdonly = getattr(os, "O_RDONLY", 0)
    try:
        dir_fd = os.open(directory, o_rdonly | flags)
    except OSError as exc:
        if exc.errno in _IGNORED_DIR_FSYNC_ERRNOS:
            return
        raise
    try:
        os.fsync(dir_fd)
    except OSError as exc:
        if exc.errno not in _IGNORED_DIR_FSYNC_ERRNOS:
            raise
    finally:
        os.close(dir_fd)


def atomic_write_bytes(path: str | Path, data: bytes, mode: int | None = None) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None:
            os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    _fsync_dir(path.parent)


def atomic_write_text(path: str | Path, text: str, mode: int | None = None) -> None:
    atomic_write_bytes(path, text.encode("utf-8"), mode=mode)
