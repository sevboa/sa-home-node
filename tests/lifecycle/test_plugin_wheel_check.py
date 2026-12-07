from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from support import Collector

from sa_home_node import host
from sa_home_node.lifecycle import update
from sa_home_node.swarm.router import NodeRouter
from sa_home_node.swarm.service import NodeService

FIXTURES = Path(__file__).parent.parent / "fixtures" / "supervisor"
REPLIES = {item["case"]: item for item in json.loads((FIXTURES / "replies.json").read_text(encoding="utf-8"))["update"]}
TAGS = "a\trefs/tags/v1.0.0\nb\trefs/tags/v1.2.0\nc\trefs/tags/v1.10.0-rc\nd\trefs/tags/v1.1.9\ne\trefs/heads/main\n"
REPO = REPLIES["check_update"]["reply"]["repo"]


class FakeRunner:
    def __init__(self) -> None:
        self.tags = TAGS

    async def __call__(self, argv: list[str], **kwargs: Any) -> tuple[int, str, str]:
        if argv[0] == "git":
            return 0, self.tags, ""
        return 0, "", ""


class FakeHost:
    update_via_task = False


class FakeDist:
    def __init__(self, name: str, version: str) -> None:
        self.name = name
        self.version = version


class FakeEntryPoint:
    def __init__(self, name: str, dist: FakeDist) -> None:
        self.name = name
        self.dist = dist

    def load(self) -> Any:
        return None


class World:
    def __init__(self, version: str = "1.1.0") -> None:
        self.runner = FakeRunner()
        self.events = Collector()
        self.node_service = NodeService("node-a", kind="workstation", version=version, router=NodeRouter("node-a"))
        update.register_update(self.node_service, repo=REPO, emit=self.events, run=self.runner)

    async def run(self, case: str) -> dict[str, Any]:
        item = REPLIES[case]
        return await self.node_service.run_command(item["action"], item["args"])


@pytest.fixture
def installed(monkeypatch: pytest.MonkeyPatch) -> dict[str, str | None]:
    holder: dict[str, str | None] = {"value": "1.1.0"}
    monkeypatch.setattr(update, "installed_version", lambda: holder["value"])
    return holder


@pytest.fixture
def world(installed: dict, monkeypatch: pytest.MonkeyPatch) -> World:
    monkeypatch.setattr(host, "current", lambda: FakeHost())
    return World()


@pytest.fixture
def plugin_entry_points(monkeypatch: pytest.MonkeyPatch) -> list[FakeEntryPoint]:
    entries = [
        FakeEntryPoint("weather", FakeDist("sa-home-weather", "0.5.0")),
        FakeEntryPoint("vpn", FakeDist("sa-home-vpn", "1.2.0")),
    ]
    monkeypatch.setattr(update.importlib.metadata, "entry_points", lambda group=None: entries)
    return entries


@pytest.fixture
def no_plugins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(update.importlib.metadata, "entry_points", lambda group=None: [])


async def test_check_update_includes_plugin_versions(world: World, plugin_entry_points: list) -> None:
    result = await world.run("check_update")
    assert result["plugins"] == [
        {"package": "sa-home-weather", "version": "0.5.0"},
        {"package": "sa-home-vpn", "version": "1.2.0"},
    ]
    assert result["running"] == "1.1.0"
    assert result["latest"] == "1.2.0"


async def test_check_update_empty_plugins_list(world: World, no_plugins: None) -> None:
    result = await world.run("check_update")
    assert result["plugins"] == []
    assert result["running"] == "1.1.0"
    assert result["latest"] == "1.2.0"
