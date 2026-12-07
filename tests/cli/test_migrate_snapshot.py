from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from sa_home_node import cli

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


def build_data_dir(root: Path) -> Path:
    data = root / "data"
    data.mkdir(parents=True)
    first = data / "kv.sqlite"
    conn = sqlite3.connect(first)
    conn.execute("CREATE TABLE kv (k TEXT, v TEXT)")
    conn.executemany("INSERT INTO kv VALUES (?,?)", (("a", "1"), ("b", "2"), ("c", "3")))
    conn.commit()
    conn.close()
    second = data / "extra.sqlite"
    conn = sqlite3.connect(second)
    conn.execute("CREATE TABLE log (msg TEXT)")
    conn.execute("INSERT INTO log VALUES ('hello')")
    conn.commit()
    conn.close()
    (data / "extra.json").write_text('{"n": 1}\n')
    (data / "node-state.json").write_text('{"id": "testnode"}\n')
    inst = data / "instances"
    inst.mkdir()
    (inst / "peer.json").write_text("{}\n")
    (data / "old.bak-20250101").write_text("backup")
    media = data / "media"
    media.mkdir()
    (media / "photo.jpg").write_text("img")
    return data


@pytest.fixture
def snapshot(tmp_path: Path, config: Path) -> tuple[Path, dict]:
    from sa_home_node.migrate_data import collect_snapshot
    build_data_dir(tmp_path)
    out = tmp_path / "snapshot"
    manifest = collect_snapshot(config_path=config, out_dir=out)
    return out, manifest


def test_manifest_written_and_returned(snapshot):
    out, manifest = snapshot
    assert (out / "manifest.json").exists()
    assert json.loads((out / "manifest.json").read_text()) == manifest


def test_database_copy_is_valid_with_known_rows(snapshot):
    out, manifest = snapshot
    entry = manifest["databases"]["kv.sqlite"]
    copy = out / "kv.sqlite"
    assert copy.is_file()
    conn = sqlite3.connect(copy)
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    conn.close()
    assert entry["integrity_check"] == "ok"
    assert entry["tables"] == {"kv": 3}
    assert entry["sha256"] == hashlib.sha256(copy.read_bytes()).hexdigest()
    assert manifest["databases"]["extra.sqlite"]["tables"] == {"log": 1}


def test_schema_recorded_from_sqlite_master(snapshot):
    _, manifest = snapshot
    schema = manifest["databases"]["kv.sqlite"]["schema"]
    row = next(item for item in schema if item["name"] == "kv")
    assert "CREATE TABLE kv" in row["sql"]


def test_copied_files_are_present(snapshot, config):
    out, _ = snapshot
    assert (out / "config.toml").read_text() == CONFIG
    assert (out / "node-state.json").exists()
    assert (out / "extra.json").exists()
    assert (out / "instances" / "peer.json").exists()


def test_excluded_paths_listed_with_sizes_and_absent(snapshot, tmp_path):
    out, manifest = snapshot
    excluded = {item["path"]: item["size"] for item in manifest["excluded"]}
    assert excluded["old.bak-20250101"] == (tmp_path / "data" / "old.bak-20250101").stat().st_size
    assert excluded["media"] == (tmp_path / "data" / "media" / "photo.jpg").stat().st_size
    assert "old.bak-20250101" not in {p.name for p in out.rglob("*")}
    assert "media" not in {p.name for p in out.rglob("*")}


def test_wal_rows_land_in_online_copy(tmp_path, config):
    from sa_home_node.migrate_data import collect_snapshot
    data = build_data_dir(tmp_path)
    live = sqlite3.connect(data / "kv.sqlite")
    live.execute("PRAGMA journal_mode=WAL")
    live.execute("INSERT INTO kv VALUES ('d', '4')")
    live.commit()
    out = tmp_path / "snapshot"
    try:
        manifest = collect_snapshot(config_path=config, out_dir=out)
        copy = out / "kv.sqlite"
        conn = sqlite3.connect(copy)
        assert conn.execute("SELECT COUNT(*) FROM kv").fetchone()[0] == 4
        conn.close()
        assert manifest["databases"]["kv.sqlite"]["tables"] == {"kv": 4}
    finally:
        live.close()


def test_cli_migrate_snapshot_exit_zero(tmp_path, config, capsys):
    build_data_dir(tmp_path)
    out = tmp_path / "snapshot"
    assert cli.main(["migrate", "snapshot", "--config", str(config), "--out", str(out)]) == 0
    out_text = capsys.readouterr().out
    assert "kv.sqlite" in out_text
    assert "S3CR3T" not in out_text
