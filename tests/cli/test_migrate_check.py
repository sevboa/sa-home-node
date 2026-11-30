from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from pydantic import BaseModel

from sa_home_node import cli
from sa_home_node.plugins import Plugin, ServiceSpec


class DemoSection(BaseModel):
    socket: str = ""


def make_plugin(name: str, services: tuple[str, ...], sections: tuple[str, ...]) -> Plugin:
    return Plugin(
        name=name,
        config_model=DemoSection,
        services=tuple(ServiceSpec(name=service, run=None, section=service) for service in services),
        sections=tuple((section, DemoSection) for section in sections),
    )


DEMO = make_plugin("demo", ("demo",), ("demo",))


def check_raw(toml_text: str, plugins: list[Plugin]):
    from sa_home_node.migrate import check

    return check(tomllib.loads(toml_text), plugins)


CLEAN = """
[node]
id = "testnode"
kind = "workstation"
data_dir = "data"
plugins = ["demo"]
content_dir = "content"
socket = "./data/node.sock"
state_path = "./data/node-state.json"
assignments = ["demo", "demo@peer"]

[swarm]
token = ""

[demo]
socket = "./data/demo.sock"
"""


def test_check_clean_config_names_everything():
    report = check_raw(CLEAN, [DEMO])
    assert report.assignments == [("demo", "demo"), ("demo", "demo")]
    assert report.sections == [("demo", "demo")]
    assert report.unknown_keys == []
    assert report.add_to_node == []


LOSSY = """
[node]
id = "testnode"
plugins = ["demo"]
content_dir = "content"
idle_poweroff = 30
power_rule = "always_on"
assignments = ["demo", "ghost"]

[swarm]
token = ""
mystery_key = 1

[demo]
socket = "./data/demo.sock"
password = "S3CR3T"

[leftover]
socket = "./data/leftover.sock"
"""


def test_check_losses_are_all_named():
    report = check_raw(LOSSY, [DEMO])
    assert ("ghost", None) in report.assignments
    assert ("demo", "demo") in report.assignments
    assert ("leftover", None) in report.sections
    assert ("demo", "demo") in report.sections
    assert "node.idle_poweroff" in report.unknown_keys
    assert "node.power_rule" in report.unknown_keys
    assert "swarm.mystery_key" in report.unknown_keys
    assert "demo.password" in report.unknown_keys


@pytest.mark.parametrize(
    ("node_lines", "expected"),
    [
        ((), ["plugins", "content_dir"]),
        (('plugins = ["demo"]',), ["content_dir"]),
        (('content_dir = "content"',), ["plugins"]),
        (('plugins = ["demo"]', 'content_dir = "content"'), []),
    ],
)
def test_add_to_node_lists_missing_node_keys(node_lines, expected):
    text = "\n".join(["[node]", 'id = "testnode"', *node_lines]) + "\n"
    report = check_raw(text, [DEMO])
    assert report.add_to_node == expected


class FakeEP:
    name = "demo"

    @staticmethod
    def load():
        return DEMO


def _config(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(text)
    return path


def test_cli_migrate_check_exit_zero(tmp_path, monkeypatch):
    monkeypatch.setattr("sa_home_node.cli.available", lambda: {"demo": FakeEP()})
    path = _config(tmp_path, CLEAN)
    assert cli.main(["migrate", "check", "--config", str(path)]) == 0


CLI_LOSSY = """
[node]
id = "testnode"
plugins = ["demo"]
content_dir = "content"
idle_poweroff = 30
assignments = ["ghost"]

[leftover]
socket = "./data/leftover.sock"
"""


def test_cli_migrate_check_exit_one_and_names_losses(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sa_home_node.cli.available", lambda: {"demo": FakeEP()})
    path = _config(tmp_path, CLI_LOSSY)
    assert cli.main(["migrate", "check", "--config", str(path)]) == 1
    out = capsys.readouterr().out
    assert "ghost" in out
    assert "leftover" in out
    assert "node.idle_poweroff" in out


CLI_SECRET = """
[node]
id = "testnode"
plugins = ["demo"]
content_dir = "content"

[demo]
socket = "./data/demo.sock"
password = "S3CR3T"
"""


def test_cli_report_prints_key_names_not_secret_values(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sa_home_node.cli.available", lambda: {"demo": FakeEP()})
    path = _config(tmp_path, CLI_SECRET)
    assert cli.main(["migrate", "check", "--config", str(path)]) == 1
    out = capsys.readouterr().out
    assert "demo.password" in out
    assert "S3CR3T" not in out
