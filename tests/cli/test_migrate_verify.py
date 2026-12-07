from __future__ import annotations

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
    conn.execute("CREATE TABLE log (msg TEXT, extra TEXT)")
    conn.execute("INSERT INTO log (msg) VALUES ('hello')")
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
def config(tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(CONFIG)
    return path


@pytest.fixture
def manifest(tmp_path: Path, config: Path) -> Path:
    from sa_home_node.migrate_data import collect_snapshot
    build_data_dir(tmp_path)
    out = tmp_path / "snapshot"
    collect_snapshot(config_path=config, out_dir=out)
    return out / "manifest.json"


def _verify(manifest_path: Path, config: Path) -> list:
    from sa_home_node.migrate_data import verify_manifest

    return verify_manifest(manifest_path=manifest_path, config_path=config)


def test_verify_zero_when_rows_only_grew(tmp_path, config, manifest):
    data = tmp_path / "data"
    conn = sqlite3.connect(data / "kv.sqlite")
    conn.execute("INSERT INTO kv VALUES ('d', '4')")
    conn.commit()
    conn.close()
    assert _verify(manifest, config) == []


def test_verify_missing_row_names_table(tmp_path, config, manifest):
    data = tmp_path / "data"
    conn = sqlite3.connect(data / "kv.sqlite")
    conn.execute("DELETE FROM kv WHERE k = 'a'")
    conn.commit()
    conn.close()
    diffs = _verify(manifest, config)
    assert len(diffs) == 1
    assert "kv" in diffs[0]


def test_verify_missing_table_names_table(tmp_path, config, manifest):
    data = tmp_path / "data"
    conn = sqlite3.connect(data / "extra.sqlite")
    conn.execute("DROP TABLE log")
    conn.commit()
    conn.close()
    diffs = _verify(manifest, config)
    assert any("log" in item for item in diffs)


@pytest.mark.parametrize(
    ("sql", "needle"),
    [
        ("ALTER TABLE log RENAME msg TO msg2", "msg"),
        ("ALTER TABLE log DROP COLUMN msg", "msg"),
    ],
)
def test_verify_column_change_is_one_diff(tmp_path, config, manifest, sql, needle):
    data = tmp_path / "data"
    conn = sqlite3.connect(data / "extra.sqlite")
    conn.execute(sql)
    conn.commit()
    conn.close()
    diffs = _verify(manifest, config)
    assert len(diffs) == 1
    assert needle in diffs[0]


def test_verify_corrupted_integrity_names_database(tmp_path, config, manifest):
    data = tmp_path / "data"
    path = data / "kv.sqlite"
    raw = path.read_bytes()
    path.write_bytes(raw[:100] + b"\x00" + raw[101:])
    diffs = _verify(manifest, config)
    assert any("kv.sqlite" in item for item in diffs)


def test_cli_migrate_verify_exit_zero(tmp_path, config, capsys):
    build_data_dir(tmp_path)
    out = tmp_path / "snapshot"
    from sa_home_node.migrate_data import collect_snapshot

    collect_snapshot(config_path=config, out_dir=out)
    code = cli.main(["migrate", "verify", "--manifest", str(out / "manifest.json"), "--config", str(config)])
    assert code == 0
    assert "S3CR3T" not in capsys.readouterr().out


def test_cli_migrate_verify_exit_one(tmp_path, config, capsys):
    data = build_data_dir(tmp_path)
    out = tmp_path / "snapshot"
    from sa_home_node.migrate_data import collect_snapshot

    collect_snapshot(config_path=config, out_dir=out)
    conn = sqlite3.connect(data / "kv.sqlite")
    conn.execute("DELETE FROM kv WHERE k = 'a'")
    conn.commit()
    conn.close()
    code = cli.main(["migrate", "verify", "--manifest", str(out / "manifest.json"), "--config", str(config)])
    assert code == 1
    assert "kv" in capsys.readouterr().out
    assert "S3CR3T" not in capsys.readouterr().out
