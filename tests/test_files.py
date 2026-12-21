from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from sa_home_node.files import atomic_write_bytes, atomic_write_text


def test_roundtrip_replaces_and_leaves_no_temp(tmp_path: Path) -> None:
    atomic_write_text(tmp_path / "a" / "t.txt", "привет")
    assert (tmp_path / "a" / "t.txt").read_bytes() == "привет".encode()
    for data in (b"\x00\xff", b"2"):
        atomic_write_bytes(tmp_path / "a" / "b.bin", data)
    assert (tmp_path / "a" / "b.bin").read_bytes() == b"2"
    assert sorted(p.name for p in (tmp_path / "a").iterdir()) == ["b.bin", "t.txt"]


def test_failure_cleans_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(src: str, dst: object) -> None:
        raise OSError("x")

    monkeypatch.setattr("sa_home_node.files.os.replace", boom)
    with pytest.raises(OSError):
        atomic_write_bytes(tmp_path / "f", b"1")
    assert list(tmp_path.iterdir()) == []


def test_atomic_write_fsyncs_file_before_replace_then_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    dir_fds: set[int] = set()
    real_open = os.open
    real_fsync = os.fsync
    real_replace = os.replace

    def track_open(path: str | os.PathLike[str], flags: int, *args: int) -> int:
        fd = real_open(path, flags, *args)
        if flags & os.O_DIRECTORY:
            dir_fds.add(fd)
        return fd

    def track_fsync(fd: int) -> None:
        events.append("fsync_dir" if fd in dir_fds else "fsync_file")
        real_fsync(fd)

    def track_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        events.append("replace")
        real_replace(src, dst)

    monkeypatch.setattr("sa_home_node.files.os.open", track_open)
    monkeypatch.setattr("sa_home_node.files.os.fsync", track_fsync)
    monkeypatch.setattr("sa_home_node.files.os.replace", track_replace)
    target = tmp_path / "state.json"
    atomic_write_bytes(target, b'{"ok":true}')
    assert events == ["fsync_file", "replace", "fsync_dir"]
    assert target.read_bytes() == b'{"ok":true}'


def test_atomic_write_without_o_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr("sa_home_node.files.os.O_DIRECTORY", raising=False)
    target = tmp_path / "win.bin"
    atomic_write_bytes(target, b"ok")
    assert target.read_bytes() == b"ok"


@pytest.mark.parametrize("code", [errno.EINVAL, errno.EBADF, errno.EROFS])
def test_atomic_write_ignores_unsupported_dir_fsync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    dir_fds: set[int] = set()
    real_open = os.open
    real_fsync = os.fsync

    def track_open(path: str | os.PathLike[str], flags: int, *args: int) -> int:
        fd = real_open(path, flags, *args)
        if flags & os.O_DIRECTORY:
            dir_fds.add(fd)
        return fd

    def fail_dir_fsync(fd: int) -> None:
        if fd in dir_fds:
            raise OSError(code, "unsupported")
        real_fsync(fd)

    monkeypatch.setattr("sa_home_node.files.os.open", track_open)
    monkeypatch.setattr("sa_home_node.files.os.fsync", fail_dir_fsync)
    target = tmp_path / "f.bin"
    atomic_write_bytes(target, b"ok")
    assert target.read_bytes() == b"ok"
