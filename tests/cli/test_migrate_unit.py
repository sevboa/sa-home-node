from __future__ import annotations

import datetime
import re
import sys
from pathlib import Path

import pytest

from sa_home_node import cli

EXE = "/custom/bin/sa-home-node"
UNIT_NAME = "sa-home-node.service"

CONFIG_TOML = """
[node]
id = "testnode"
kind = "workstation"
data_dir = "data"
plugins = []
content_dir = "content"
"""


@pytest.fixture
def unit_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


@pytest.fixture
def config_path(tmp_path):
    d = tmp_path / "cfg"
    d.mkdir()
    p = d / "config.toml"
    p.write_text(CONFIG_TOML)
    return p


PROTOTYPE_INVARIANT_LINES = (
    "Description=sa-home-node (нода: супервизор monitor и telegram-bot)",
    "After=network.target",
    "Type=simple",
    "ExecStartPre=/bin/sh -c 'until getent hosts api.telegram.org >/dev/null 2>&1; do sleep 3; done'",
    "Restart=on-failure",
    "RestartSec=5",
    "TimeoutStartSec=300",
    "KillSignal=SIGTERM",
    "TimeoutStopSec=150",
    "WantedBy=default.target",
)


def test_unit_keeps_prototype_invariant_lines(config_path, unit_home):
    from sa_home_node.migrate import unit

    text = unit(config_path, write=False, executable=EXE)
    for line in PROTOTYPE_INVARIANT_LINES:
        assert line in text, f"line lost: {line}"


def test_execstart_is_run_subcommand_with_config(config_path, unit_home):
    from sa_home_node.migrate import unit

    text = unit(config_path, write=False, executable=EXE)
    line = next(l for l in text.splitlines() if l.startswith("ExecStart="))
    assert line == f"ExecStart={EXE} run --config {config_path}"


def test_path_env_puts_local_bin_first(config_path, unit_home):
    from sa_home_node.migrate import unit

    text = unit(config_path, write=False, executable=EXE)
    line = next(l for l in text.splitlines() if l.startswith("Environment=PATH="))
    value = line[len("Environment=PATH=") :]
    assert value.split(":")[0] == str(unit_home / ".local/bin")
    assert "/usr/bin" in value


def test_working_directory_defaults_to_config_dir(config_path, unit_home):
    from sa_home_node.migrate import unit

    text = unit(config_path, write=False, executable=EXE)
    assert f"WorkingDirectory={config_path.parent}" in text


def test_working_directory_taken_from_installed_unit(unit_home, config_path):
    from sa_home_node.migrate import unit

    svc_dir = unit_home / ".config/systemd/user"
    svc_dir.mkdir(parents=True)
    (svc_dir / UNIT_NAME).write_text("[Service]\nWorkingDirectory=/opt/installed\n")
    text = unit(config_path, write=False, executable=EXE)
    assert "WorkingDirectory=/opt/installed" in text


def test_unit_text_is_stable_and_date_free(config_path, unit_home):
    from sa_home_node.migrate import unit

    first = unit(config_path, write=False, executable=EXE)
    second = unit(config_path, write=False, executable=EXE)
    assert first == second
    assert re.search(r"\d{4}-\d{2}-\d{2}", first) is None


def test_first_write_creates_unit_without_bak(unit_home, config_path):
    from sa_home_node.migrate import unit

    text = unit(config_path, write=True, executable=EXE)
    svc_dir = unit_home / ".config/systemd/user"
    assert (svc_dir / UNIT_NAME).read_text() == text
    assert [p.name for p in svc_dir.iterdir()] == [UNIT_NAME]


def test_second_write_keeps_old_content_as_bak(unit_home, config_path):
    from sa_home_node.migrate import unit

    svc_dir = unit_home / ".config/systemd/user"
    svc_dir.mkdir(parents=True)
    (svc_dir / UNIT_NAME).write_text("OLD UNIT CONTENT\n")
    text = unit(config_path, write=True, executable=EXE)
    target = svc_dir / UNIT_NAME
    assert target.read_text() == text
    baks = [p for p in svc_dir.iterdir() if p.name.startswith(".bak-")]
    assert len(baks) == 1
    assert datetime.date.today().isoformat() in baks[0].name
    assert baks[0].read_text() == "OLD UNIT CONTENT\n"


def test_cli_print_without_write_touches_no_disk(unit_home, config_path, monkeypatch, capsys):
    from sa_home_node.migrate import unit

    monkeypatch.setattr(sys, "argv", [EXE, "migrate", "unit", "--config", str(config_path)])
    text = unit(config_path, write=False, executable=str(Path(EXE).resolve()))
    assert cli.main(["migrate", "unit", "--config", str(config_path)]) == 0
    assert capsys.readouterr().out == text + "\n"
    assert list(unit_home.rglob("*")) == []
    assert config_path.read_text() == CONFIG_TOML


def test_cli_write_creates_unit_file(unit_home, config_path, monkeypatch, capsys):
    from sa_home_node.migrate import unit

    monkeypatch.setattr(sys, "argv", [EXE, "migrate", "unit", "--config", str(config_path), "--write"])
    text = unit(config_path, write=False, executable=str(Path(EXE).resolve()))
    assert cli.main(["migrate", "unit", "--config", str(config_path), "--write"]) == 0
    target = unit_home / ".config/systemd/user" / UNIT_NAME
    assert target.read_text() == text
    assert capsys.readouterr().out == text + "\n"
    assert config_path.read_text() == CONFIG_TOML
