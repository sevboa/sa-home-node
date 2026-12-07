from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from sa_home_node.migrate_data import collect_snapshot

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
token = ""

[demo]
socket = "./data/demo.sock"
password = "S3CR3T"
"""


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(CONFIG)
    return path


@pytest.fixture
def snapshot(tmp_path: Path, config: Path) -> Path:
    (tmp_path / "data").mkdir()
    out = tmp_path / "snapshot"
    collect_snapshot(config_path=config, out_dir=out)
    return out


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    return tmp_path / "stand"


def test_stand_config_id_is_prefixed_original(snapshot, workdir):
    from sa_home_node.migrate_stand import stand_config

    text = stand_config(snapshot, workdir, [])
    node = tomllib.loads(text)["node"]
    assert node["id"].startswith("stand-")
    assert "testnode" in node["id"]


def test_stand_config_listen_is_local_only(snapshot, workdir):
    from sa_home_node.migrate_stand import stand_config

    text = stand_config(snapshot, workdir, [])
    node = tomllib.loads(text)["node"]
    assert node["listen"] == []


def test_stand_config_swarm_token_differs_from_snapshot(snapshot, workdir):
    from sa_home_node.migrate_stand import stand_config

    text = stand_config(snapshot, workdir, [])
    swarm = tomllib.loads(text)["swarm"]
    snapshot_token = tomllib.loads((snapshot / "config.toml").read_text())["swarm"]["token"]
    assert swarm["token"]
    assert swarm["token"] != snapshot_token


def test_stand_config_swarm_has_no_join_or_discovery(snapshot, workdir):
    from sa_home_node.migrate_stand import stand_config

    text = stand_config(snapshot, workdir, [])
    swarm = tomllib.loads(text)["swarm"]
    assert "join" not in swarm
    assert "discovery" not in swarm


def test_stand_config_paths_live_in_workdir(snapshot, workdir):
    from sa_home_node.migrate_stand import stand_config

    text = stand_config(snapshot, workdir, [])
    node = tomllib.loads(text)["node"]
    assert str(workdir) in node["data_dir"]
    assert str(workdir) in node["socket"]
    assert str(workdir) in node["state_path"]
