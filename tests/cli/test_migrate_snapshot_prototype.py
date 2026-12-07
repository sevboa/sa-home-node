from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from sa_home_node import cli

CONFIG = """
[node]
id = "testnode"
kind = "workstation"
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


def build_data_dir(root: Path) -> Path:
    data = root / "data"
    data.mkdir(parents=True)
    first = data / "kv.sqlite"
    conn = sqlite3.connect(first)
    conn.execute("CREATE TABLE kv (k TEXT, v TEXT)")
    conn.executemany("INSERT INTO kv VALUES (?,?)", (("a", "1"), ("b", "2"), ("c", "3")))
    conn.commit()
    conn.close()
    (data / "extra.json").write_text('{"n": 1}\n')
    (data / "node-state.json").write_text('{"id": "testnode"}\n')
    nested = data / "logs"
    nested.mkdir()
    (nested / "peer.json").write_text('{"peer": "one"}\n')
    away = data / "away-media"
    away.mkdir()
    (away / "a.jpg").write_text("img-a")
    (away / "b.mp4").write_text("video-b")
    return data


@pytest.fixture
def snapshot(tmp_path: Path, config: Path) -> tuple[Path, dict]:
    from sa_home_node.migrate_data import collect_snapshot

    build_data_dir(tmp_path)
    out = tmp_path / "snapshot"
    manifest = collect_snapshot(config_path=config, out_dir=out)
    return out, manifest


def test_default_data_dir_next_to_config(snapshot, config):
    out, manifest = snapshot
    assert "kv.sqlite" in manifest["databases"]
    assert (out / "config.toml").exists()
    assert (out / "node-state.json").exists()


def test_away_media_excluded_with_total_size_and_absent(snapshot, tmp_path):
    out, manifest = snapshot
    excluded = {item["path"]: item["size"] for item in manifest["excluded"]}
    assert excluded["away-media"] == sum(
        (tmp_path / "data" / "away-media" / name).stat().st_size for name in ("a.jpg", "b.mp4")
    )
    assert "away-media" not in {p.name for p in out.rglob("*")}


def test_nested_json_copied_with_paths(snapshot):
    out, _ = snapshot
    assert (out / "extra.json").read_text() == '{"n": 1}\n'
    assert (out / "logs" / "peer.json").read_text() == '{"peer": "one"}\n'


def test_cli_migrate_snapshot_exit_zero_without_secrets(tmp_path, config, capsys):
    build_data_dir(tmp_path)
    out = tmp_path / "snapshot"
    assert cli.main(["migrate", "snapshot", "--config", str(config), "--out", str(out)]) == 0
    out_text = capsys.readouterr().out
    assert "kv.sqlite" in out_text
    assert "S3CR3T" not in out_text


def test_missing_config_raises_snapshot_error(tmp_path):
    from sa_home_node.migrate_data import SnapshotError, collect_snapshot

    out = tmp_path / "snapshot"
    with pytest.raises(SnapshotError, match="конфига"):
        collect_snapshot(config_path=tmp_path / "missing.toml", out_dir=out)
