from __future__ import annotations

import tomllib
from pathlib import Path


def test_load_plugins_empty_returns_monitor_tasks_metrics():
    from sa_home_node.plugins import load_plugins

    names = [p.name for p in load_plugins([])]
    assert names == ["monitor", "tasks", "metrics"]


def test_plugin_bot_type_is_object_str_or_none():
    import typing

    from sa_home_node.plugins import Plugin

    assert typing.get_type_hints(Plugin)["bot"] == object | str | None


def test_stand_config_does_not_touch_telegram(tmp_path: Path):
    from sa_home_node.migrate_stand import stand_config

    snapshot = tmp_path / "snap"
    snapshot.mkdir()
    (snapshot / "config.toml").write_text(
        '[node]\n'
        'id = "test"\n'
        'data_dir = "data"\n'
        'socket = "./data/node.sock"\n'
        'state_path = "./data/node-state.json"\n'
        '\n'
        '[telegram]\n'
        'token = "SECRET"\n'
    )
    workdir = tmp_path / "work"
    workdir.mkdir()
    result = tomllib.loads(stand_config(snapshot, workdir, []))
    assert result["telegram"]["token"] == "SECRET"


def test_unit_no_execstartpre_telegram(tmp_path: Path, monkeypatch):
    from sa_home_node.migrate import unit

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    config_path = tmp_path / "config.toml"
    config_path.write_text('[node]\nid = "n"\n')
    text = unit(config_path, write=False, executable="/usr/bin/sa-home-node")
    assert "api.telegram.org" not in text
    assert "telegram-bot" not in text
