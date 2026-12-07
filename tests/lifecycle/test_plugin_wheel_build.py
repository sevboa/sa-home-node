import hashlib
import json
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from sa_home_node import cli

PYPROJECT = """\
[build-system]
requires = ["setuptools>=68", "wheel"]
build-backend = "setuptools.build_meta"

[project]
name = "exampleplug"
version = "1.2.3"

[project.entry-points."sa_home_node.plugins"]
example = "exampleplug:PLUGIN"
"""

WHEEL_NAME = "exampleplug-1.2.3-py3-none-any.whl"


def make_clone(clone: Path) -> Path:
    clone.mkdir()
    (clone / "pyproject.toml").write_text(PYPROJECT)
    (clone / "exampleplug.py").write_text("PLUGIN = None\n")
    return clone


class FakeRun:
    def __init__(self) -> None:
        self.calls: list[tuple[tuple, Path | None]] = []

    def __call__(self, argv, *args, **kw):
        cwd = kw.get("cwd")
        self.calls.append((tuple(argv), Path(cwd) if cwd else None))
        if argv[0] == "git":
            return SimpleNamespace(returncode=0)
        if argv[0] == sys.executable:
            meta = tomllib.loads((Path(cwd) / "pyproject.toml").read_text(encoding="utf-8"))
            name, version = meta["project"]["name"], meta["project"]["version"]
            (Path(cwd) / WHEEL_NAME).write_bytes(f"wheels:{name}-{version}".encode())
        return SimpleNamespace(returncode=0)


@pytest.fixture
def build(tmp_path, monkeypatch):
    clone, out = tmp_path / "clone", tmp_path / "out"
    make_clone(clone)
    out.mkdir()
    fake = FakeRun()
    monkeypatch.setattr(subprocess, "run", fake)

    def call() -> int:
        return cli.main(["plugins", "build", str(clone), "v1.2.3", "--out", str(out)])

    return call, fake, clone, out


def test_build_writes_wheel_and_record(build):
    from sa_home_node.wheels import build_wheels

    call, fake, _clone, out = build
    assert build_wheels.__name__ == "build_wheels"
    assert call() == 0
    assert fake.calls
    wheel = out / WHEEL_NAME
    assert wheel.is_file()
    record = json.loads((out / "wheels.json").read_text(encoding="utf-8"))
    assert record == [
        {
            "package": "exampleplug",
            "version": "1.2.3",
            "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
            "файл": WHEEL_NAME,
        },
    ]


def test_repeat_builds_nothing(build):
    from sa_home_node.wheels import build_wheels

    call, fake, _clone, out = build
    assert build_wheels.__name__ == "build_wheels"
    assert call() == 0
    assert call() == 0
    builds = [argv for argv, cwd in fake.calls if argv[0] == sys.executable]
    assert len(builds) == 1
    record = json.loads((out / "wheels.json").read_text(encoding="utf-8"))
    assert len(record) == 1
    assert (out / WHEEL_NAME).is_file()
