from __future__ import annotations

from pathlib import Path

import pytest
from support import TOKEN, StubService, free_port, start_server

from sa_home_node import plugins
from sa_home_node.ctl.cli import build_parser
from sa_home_node.ctl.run import run
from sa_home_node.example import PLUGIN
from sa_home_node.proto.describe import ActionSpec


class NodeStub(StubService):
    def __init__(self, replies: dict) -> None:
        super().__init__(
            "n1",
            service="node",
            actions=(ActionSpec("example_ping", "Проверить связь с нодой"),),
        )
        self.replies = replies
        self.calls: list[tuple[str, dict]] = []

    async def run_command(self, action: str, args: dict) -> dict:
        self.calls.append((action, args))
        return self.replies.get(action, {})


class FakeEP:
    def __init__(self, name: str, value: object) -> None:
        self.name = name
        self._value = value

    def load(self) -> object:
        return self._value


def patch_eps(monkeypatch: pytest.MonkeyPatch, eps: dict[str, FakeEP]) -> None:
    monkeypatch.setattr(plugins, "available", lambda: eps)


async def call(config: Path, *argv: str) -> int:
    return await run(build_parser("nodectl").parse_args(["--config", str(config), *argv]))


def test_example_plugin_declares_one_command() -> None:
    (command,) = PLUGIN.ctl_commands
    assert command.name == "example_ping"


@pytest.fixture
async def node(tmp_path: Path):
    port = free_port()
    stub = NodeStub({"example_ping": {"pong": "Привет"}})
    server = await start_server(f"tcp://127.0.0.1:{port}", stub)
    config = tmp_path / "config.toml"
    config.write_text(
        f'[node]\nid = "n1"\nsocket = "tcp://127.0.0.1:{port}"\n\n[swarm]\ntoken = "{TOKEN}"\n',
        encoding="utf-8",
    )
    yield stub, config, port
    await server.stop()


async def test_ctl_runs_example_ping_and_prints_reply(node, monkeypatch, capsys) -> None:
    stub, config, _port = node
    patch_eps(monkeypatch, {"example": FakeEP("example", PLUGIN)})
    assert await call(config, "example_ping") == 0
    assert stub.calls == [("example_ping", {})]
    out = capsys.readouterr().out
    assert "Привет" in out
