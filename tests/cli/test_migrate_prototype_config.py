from __future__ import annotations

import json
import sqlite3
import tomllib
from pathlib import Path

import pytest

PROTOTYPE_CONFIG_NO_PATHS = """
[node]
id = "testnode"
kind = "workstation"
socket = "./data/node.sock"
assignments = []

[swarm]
token = ""
"""


def build_work_data(work_dir: Path) -> Path:
    data = work_dir / "data"
    data.mkdir(parents=True)
    conn = sqlite3.connect(data / "kv.sqlite")
    conn.execute("CREATE TABLE kv (k TEXT, v TEXT)")
    conn.executemany("INSERT INTO kv VALUES (?,?)", (("a", "1"), ("b", "2")))
    conn.commit()
    conn.close()
    (data / "node-state.json").write_text(json.dumps({"id": "testnode"}) + "\n")
    return data


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    cfg_dir = tmp_path / "etc"
    cfg_dir.mkdir()
    cfg = cfg_dir / "config.toml"
    cfg.write_text(PROTOTYPE_CONFIG_NO_PATHS)
    return cfg_dir


@pytest.fixture
def work_dir(tmp_path: Path) -> Path:
    wd = tmp_path / "runtime"
    wd.mkdir()
    build_work_data(wd)
    return wd


@pytest.fixture
def snapshot(tmp_path: Path, config_dir: Path, work_dir: Path) -> tuple[Path, dict]:
    from sa_home_node.migrate_data import collect_snapshot

    cfg = config_dir / "config.toml"
    out = tmp_path / "snapshot"
    manifest = collect_snapshot(config_path=cfg, out_dir=out, work_dir=work_dir)
    return out, manifest


def test_snapshot_copies_db_and_state_from_work_dir(snapshot):
    out, manifest = snapshot
    assert "kv.sqlite" in manifest["databases"]
    assert (out / "kv.sqlite").is_file()
    assert (out / "node-state.json").is_file()


def test_snapshot_work_dir_defaults_to_config_parent(tmp_path: Path):
    from sa_home_node.migrate_data import collect_snapshot

    cfg_dir = tmp_path / "node"
    cfg_dir.mkdir()
    cfg = cfg_dir / "config.toml"
    cfg.write_text(PROTOTYPE_CONFIG_NO_PATHS)
    build_work_data(cfg_dir)
    out = tmp_path / "snap"
    manifest = collect_snapshot(config_path=cfg, out_dir=out)
    assert "kv.sqlite" in manifest["databases"]
    assert (out / "node-state.json").is_file()


def test_verify_finds_diff_in_work_dir(tmp_path: Path, config_dir: Path, work_dir: Path):
    from sa_home_node.migrate_data import collect_snapshot, verify_manifest

    cfg = config_dir / "config.toml"
    out = tmp_path / "snapshot"
    collect_snapshot(config_path=cfg, out_dir=out, work_dir=work_dir)
    (work_dir / "data" / "kv.sqlite").unlink()
    diffs = verify_manifest(manifest_path=out / "manifest.json", config_path=cfg, work_dir=work_dir)
    assert "kv.sqlite" in diffs[0]


def test_stand_config_from_snapshot_without_paths(tmp_path: Path, snapshot):
    from sa_home_node.migrate_stand import stand_config

    out, _ = snapshot
    workdir = tmp_path / "stand"
    text = stand_config(out, workdir)
    node = tomllib.loads(text)["node"]
    assert node["data_dir"] == str(workdir)
    assert node["socket"] == str(workdir / "node.sock")
    assert node["state_path"] == str(workdir / "node-state.json")
