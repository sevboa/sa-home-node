from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from support import TOKEN, StubService, free_port, start_server

from sa_home_node import plugins
from sa_home_node.ctl.cli import build_parser
from sa_home_node.ctl.run import run
from sa_home_node.plugins import Plugin, PluginError, load_plugins
from sa_home_node.proto.describe import ActionSpec

if TYPE_CHECKING:
    from sa_home_node.plugins import CtlCommand, CtlContext


class NodeStub(StubService):
    def __init__(self, replies: dict) -> None:
        super().__init__(
            "n1",
            service="node",
            actions=(ActionSpec("scan", "scan"),),
        )
        self.replies = replies
        self.calls: list[tuple[str, dict]] = []

    async def run_command(self, action: str, args: dict) -> dict:
        self.calls.append((action, args))
        reply = self.replies.get(action, {})
        if isinstance(reply, Exception):
            raise reply
        return reply


class FakeEP:
    def __init__(self, name: str, value: object) -> None:
        self.name = name
        self._value = value

    def load(self) -> object:
        return self._value


def patch_eps(monkeypatch: pytest.MonkeyPatch, eps: dict[str, FakeEP]) -> None:
    monkeypatch.setattr(plugins, "available", lambda: eps)


def ctl_command(name: str, help: str, add_arguments, run) -> "CtlCommand":  # noqa: UP037
    from sa_home_node.plugins import CtlCommand

    return CtlCommand(name=name, help=help, add_arguments=add_arguments, run=run)


def ctl_plugin(name: str, *commands: "CtlCommand") -> Plugin:  # noqa: UP037
    return Plugin(name=name, ctl_commands=commands)


def no_arguments(parser: argparse.ArgumentParser) -> None:
    pass


async def noop_run(ctx: "CtlContext", args: argparse.Namespace) -> int:  # noqa: UP037
    return 0


def write_config(tmp_path: Path) -> Path:
    config = tmp_path / "config.toml"
    config.write_text(
        f'[node]\nid = "n1"\nsocket = "tcp://127.0.0.1:{free_port()}"\n\n[swarm]\ntoken = "{TOKEN}"\n',
        encoding="utf-8",
    )
    return config


async def call(config: Path, *argv: str) -> int:
    return await run(build_parser("nodectl").parse_args(["--config", str(config), *argv]))


@pytest.fixture
async def node(tmp_path: Path):
    port = free_port()
    stub = NodeStub({})
    server = await start_server(f"tcp://127.0.0.1:{port}", stub)
    config = tmp_path / "config.toml"
    config.write_text(
        f'[node]\nid = "n1"\nsocket = "tcp://127.0.0.1:{port}"\n\n[swarm]\ntoken = "{TOKEN}"\n',
        encoding="utf-8",
    )
    yield stub, config, port
    await server.stop()


async def test_command_argument_and_code(monkeypatch, tmp_path: Path) -> None:
    seen: dict[str, object] = {}

    def add_arguments(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("name")

    async def run(ctx: "CtlContext", args: argparse.Namespace) -> int:  # noqa: UP037
        seen["name"] = args.name
        return 7

    plugin = ctl_plugin(
        "plug", ctl_command("greet", "Передать привет по имени", add_arguments, run)
    )
    patch_eps(monkeypatch, {"plug": FakeEP("plug", plugin)})
    config = write_config(tmp_path)
    assert await call(config, "greet", "world") == 7
    assert seen["name"] == "world"


async def test_command_reads_config_and_calls(monkeypatch, node) -> None:
    stub, config, port = node
    stub.replies["scan"] = {"answer": "pong"}
    seen: dict[str, object] = {}

    async def run(ctx: "CtlContext", args: argparse.Namespace) -> int:  # noqa: UP037
        seen["node_id"] = ctx.config.node.id
        seen["endpoint"] = str(ctx.endpoint)
        seen["token"] = ctx.token
        seen["result"] = await ctx.call("node", "scan", {"a": 1})
        return 0

    plugin = ctl_plugin("plug", ctl_command("ping", "Проверить связь с нодой", no_arguments, run))
    patch_eps(monkeypatch, {"plug": FakeEP("plug", plugin)})
    assert await call(config, "ping") == 0
    assert seen["node_id"] == "n1"
    assert seen["token"] == TOKEN
    assert seen["endpoint"] == f"tcp://127.0.0.1:{port}"
    assert stub.calls == [("scan", {"a": 1})]
    assert seen["result"] == {"answer": "pong"}


async def test_other_plugin_command_not_run(monkeypatch, tmp_path: Path) -> None:
    ran: list[str] = []

    async def alpha_run(ctx: "CtlContext", args: argparse.Namespace) -> int:  # noqa: UP037
        ran.append("alpha")
        return 0

    async def beta_run(ctx: "CtlContext", args: argparse.Namespace) -> int:  # noqa: UP037
        ran.append("beta")
        return 0

    alpha = ctl_plugin("plug-a", ctl_command("alpha", "Команда альфы", no_arguments, alpha_run))
    beta = ctl_plugin("plug-b", ctl_command("beta", "Команда беты", no_arguments, beta_run))
    patch_eps(
        monkeypatch,
        {"plug-a": FakeEP("plug-a", alpha), "plug-b": FakeEP("plug-b", beta)},
    )
    config = write_config(tmp_path)
    assert await call(config, "beta") == 0
    assert ran == ["beta"]


async def test_unknown_command_name(monkeypatch, tmp_path: Path) -> None:
    plugin = ctl_plugin("plug", ctl_command("greet", "Передать привет по имени", no_arguments, noop_run))
    patch_eps(monkeypatch, {"plug": FakeEP("plug", plugin)})
    config = write_config(tmp_path)
    with pytest.raises(SystemExit):
        build_parser("nodectl").parse_args(["--config", str(config), "nope"])


def test_help_shows_plugin_group(monkeypatch) -> None:
    plugin = ctl_plugin("plug", ctl_command("greet", "Передать привет по имени", no_arguments, noop_run))
    patch_eps(monkeypatch, {"plug": FakeEP("plug", plugin)})
    help_text = build_parser("nodectl").format_help()
    assert "Команды плагинов" in help_text
    assert "greet" in help_text
    assert "Передать привет" in help_text


def test_help_without_plugins(monkeypatch) -> None:
    patch_eps(monkeypatch, {})
    help_text = build_parser("nodectl").format_help()
    assert "Команды плагинов" not in help_text


def test_duplicate_command_between_plugins(monkeypatch) -> None:
    first = ctl_plugin("a", ctl_command("dup", "Первый дубликат", no_arguments, noop_run))
    second = ctl_plugin("b", ctl_command("dup", "Второй дубликат", no_arguments, noop_run))
    patch_eps(monkeypatch, {"a": FakeEP("a", first), "b": FakeEP("b", second)})
    with pytest.raises(PluginError):
        load_plugins(["a", "b"])


def test_duplicate_command_with_builtin(monkeypatch) -> None:
    plugin = ctl_plugin("x", ctl_command("status", "Команда со встроенным именем", no_arguments, noop_run))
    patch_eps(monkeypatch, {"x": FakeEP("x", plugin)})
    with pytest.raises(PluginError):
        load_plugins(["x"])
