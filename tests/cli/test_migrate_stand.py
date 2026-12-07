from __future__ import annotations

import sqlite3
import tomllib
from pathlib import Path

import pytest
from pydantic import BaseModel

from sa_home_node import cli
from sa_home_node.bot.plugin import PLUGIN as BOT
from sa_home_node.config import load_config
from sa_home_node.metrics.plugin import PLUGIN as METRICS
from sa_home_node.migrate_data import collect_snapshot
from sa_home_node.monitor.plugin import PLUGIN as MONITOR
from sa_home_node.plugins import Plugin
from sa_home_node.tasks.plugin import PLUGIN as TASKS

CONFIG = """
[node]
id = "testnode"
kind = "workstation"
data_dir = "data"
content_dir = "content"
socket = "./data/node.sock"
state_path = "./data/node-state.json"
assignments = []

[swarm]
token = "OLD-SWARM-TOKEN"

[telegram]
token = "SECRET-TOKEN"

[metrics]
exporter_port = 9100
grafana_port = 3000
vm_port = 8428
grafana_public_url = "http://192.168.1.5:3000"

[demo]
password = "S3CR3T"
user = "demo-user"
key = "K3Y"
"""

CLEAN_CONFIG = """
[node]
id = "testnode"
kind = "workstation"
data_dir = "data"
socket = "./data/node.sock"
state_path = "./data/node-state.json"
assignments = []

[swarm]
token = "OLD-SWARM-TOKEN"

[metrics]
exporter_port = 9100
"""

SNAPSHOT_FILES = ("config.toml", "kv.sqlite", "extra.json", "node-state.json", "instances/peer.json")
SERVICE_PORTS = ("exporter_port", "grafana_port", "vm_port")


class DemoConfig(BaseModel):
    password: str = ""
    user: str = ""
    key: str = ""


CORE_PLUGINS = [MONITOR, TASKS, METRICS, BOT]


def build_data_dir(root: Path) -> Path:
    data = root / "data"
    data.mkdir(parents=True)
    conn = sqlite3.connect(data / "kv.sqlite")
    conn.execute("CREATE TABLE kv (k TEXT, v TEXT)")
    conn.executemany("INSERT INTO kv VALUES (?,?)", (("a", "1"), ("b", "2")))
    conn.commit()
    conn.close()
    (data / "extra.json").write_text('{"n": 1}\n')
    (data / "node-state.json").write_text('{"id": "testnode"}\n')
    inst = data / "instances"
    inst.mkdir()
    (inst / "peer.json").write_text("{}\n")
    return data


def demo_plugin() -> Plugin:
    return Plugin(name="demo", config_model=DemoConfig, stand_secrets=("password", "key"))


def line_with(out: str, needle: str) -> str:
    for line in out.splitlines():
        if needle in line:
            return line
    raise AssertionError(f"нет строки с {needle!r} в выводе:\n{out}")


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(CONFIG)
    return path


@pytest.fixture
def snapshot(tmp_path: Path, config: Path) -> Path:
    build_data_dir(tmp_path)
    out = tmp_path / "snapshot"
    collect_snapshot(config_path=config, out_dir=out)
    return out


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    return tmp_path / "stand"


@pytest.fixture
def clean_config(tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(CLEAN_CONFIG)
    return path


@pytest.fixture
def clean_snapshot(tmp_path: Path, clean_config: Path) -> Path:
    (tmp_path / "data").mkdir()
    out = tmp_path / "snapshot"
    collect_snapshot(config_path=clean_config, out_dir=out)
    return out


def deploy(
    tmp_path: Path, snapshot: Path, capsys, workdir: Path | None = None, force: bool = False
) -> tuple[Path, str, str, int]:
    if workdir is None:
        workdir = tmp_path / "stand"
    argv = ["migrate", "stand", "--config", str(snapshot / "config.toml"), "--dir", str(workdir)]
    if force:
        argv.append("--force")
    code = cli.main(argv)
    cap = capsys.readouterr()
    return workdir, cap.out, cap.err, code


@pytest.mark.parametrize("field", ("password", "key"))
def test_stand_config_blanks_plugin_stand_secrets(field, snapshot, workdir):
    from sa_home_node.migrate_stand import stand_config

    demo = tomllib.loads(stand_config(snapshot, workdir, [demo_plugin()]))["demo"]
    assert demo[field] == ""


def test_stand_config_keeps_plugin_non_secret_fields(snapshot, workdir):
    from sa_home_node.migrate_stand import stand_config

    demo = tomllib.loads(stand_config(snapshot, workdir, [demo_plugin()]))["demo"]
    assert demo["user"] == "demo-user"


def test_stand_config_blanks_core_telegram_token(snapshot, workdir):
    from sa_home_node.migrate_stand import stand_config

    telegram = tomllib.loads(stand_config(snapshot, workdir, [BOT]))["telegram"]
    assert telegram["token"] == ""


@pytest.mark.parametrize("field", SERVICE_PORTS)
def test_stand_config_service_port_differs_from_snapshot(field, snapshot, workdir):
    from sa_home_node.migrate_stand import stand_config

    stand = tomllib.loads(stand_config(snapshot, workdir, CORE_PLUGINS))
    snap = tomllib.loads((snapshot / "config.toml").read_text())
    assert stand["metrics"][field] != snap["metrics"][field]


def test_stand_config_service_endpoint_is_loopback(snapshot, workdir):
    from sa_home_node.migrate_stand import stand_config

    metrics = tomllib.loads(stand_config(snapshot, workdir, CORE_PLUGINS))["metrics"]
    assert metrics["grafana_public_url"].startswith("http://127.0.0.1")


@pytest.mark.parametrize("name", SNAPSHOT_FILES)
def test_deploy_writes_snapshot_file(name, tmp_path: Path, snapshot: Path, capsys):
    workdir, _out, _err, code = deploy(tmp_path, snapshot, capsys)
    assert code == 0
    assert (workdir / name).is_file()


def test_deploy_writes_stand_config(tmp_path: Path, snapshot: Path, capsys):
    workdir, _out, _err, code = deploy(tmp_path, snapshot, capsys)
    assert code == 0
    node = tomllib.loads((workdir / "config.toml").read_text())["node"]
    assert node["id"].startswith("stand-")
    assert "testnode" in node["id"]


def test_deploy_blanks_core_telegram_token(tmp_path: Path, snapshot: Path, capsys):
    workdir, _out, _err, code = deploy(tmp_path, snapshot, capsys)
    assert code == 0
    telegram = tomllib.loads((workdir / "config.toml").read_text())["telegram"]
    assert telegram["token"] == ""


def test_deploy_output_has_no_secrets(tmp_path: Path, snapshot: Path, capsys):
    _workdir, out, err, code = deploy(tmp_path, snapshot, capsys)
    assert code == 0
    text = out + err
    assert "SECRET-TOKEN" not in text
    assert "OLD-SWARM-TOKEN" not in text
    assert "S3CR3T" not in text
    assert "K3Y" not in text


def test_deploy_prints_run_and_ctl_commands(tmp_path: Path, snapshot: Path, capsys):
    workdir, out, _err, code = deploy(tmp_path, snapshot, capsys)
    assert code == 0
    cfg = workdir / "config.toml"
    run_line = line_with(out, "run --config")
    assert str(cfg) in run_line
    ctl_line = line_with(out, "ctl status")
    assert str(cfg) in ctl_line


def test_deploy_stand_config_loads_as_node_config(tmp_path: Path, snapshot: Path, capsys):
    workdir, _out, _err, code = deploy(tmp_path, snapshot, capsys)
    assert code == 0
    cfg = load_config(workdir / "config.toml")
    assert cfg.node.id.startswith("stand-")
    assert cfg.node.listen == []


def test_nonempty_dir_without_force_is_refused(tmp_path: Path, clean_snapshot: Path, capsys):
    workdir = tmp_path / "stand"
    workdir.mkdir()
    marker = workdir / "keep.toml"
    marker.write_text("OLD\n")
    argv = ["migrate", "stand", "--config", str(clean_snapshot / "config.toml"), "--dir", str(workdir)]
    code = cli.main(argv)
    cap = capsys.readouterr()
    assert code == 1
    assert str(workdir) in cap.out + cap.err
    assert marker.read_text() == "OLD\n"
    assert not (workdir / "config.toml").exists()


def test_nonempty_dir_with_force_rewrites(tmp_path: Path, snapshot: Path, capsys):
    workdir = tmp_path / "stand"
    workdir.mkdir()
    marker = workdir / "keep.toml"
    marker.write_text("OLD\n")
    argv = ["migrate", "stand", "--config", str(snapshot / "config.toml"), "--dir", str(workdir), "--force"]
    code = cli.main(argv)
    capsys.readouterr()
    assert code == 0
    node = tomllib.loads((workdir / "config.toml").read_text())["node"]
    assert node["id"].startswith("stand-")
    assert (workdir / "kv.sqlite").is_file()
    assert marker.read_text() == "OLD\n"


def test_missing_snapshot_config_exit_two(tmp_path: Path, capsys):
    workdir = tmp_path / "stand"
    argv = ["migrate", "stand", "--config", str(tmp_path / "missing.toml"), "--dir", str(workdir)]
    code = cli.main(argv)
    cap = capsys.readouterr()
    assert code == 2
    assert str(tmp_path / "missing.toml") in cap.out + cap.err
