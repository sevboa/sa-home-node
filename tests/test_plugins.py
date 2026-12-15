import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel
from support import spec

from sa_home_node import plugins
from sa_home_node.config import ConfigError, NodeConfig, load_config
from sa_home_node.content import ContentError, ContentStore
from sa_home_node.fixups.core import Fixup
from sa_home_node.plugins import (
    Plugin,
    PluginError,
    ServiceContext,
    ServiceSpec,
    bind_power_blockers,
    load_plugins,
    make_context,
)


class PlugModel(BaseModel):
    key: str = "v"


class FakeEP:
    def __init__(self, name: str, value: object) -> None:
        self.name = name
        self._value = value

    def load(self) -> object:
        return self._value


def patch_eps(monkeypatch: pytest.MonkeyPatch, eps: dict[str, FakeEP]) -> None:
    monkeypatch.setattr(plugins, "available", lambda: eps)


def write_config(tmp_path: Path, text: str) -> NodeConfig:
    path = tmp_path / "config.toml"
    path.write_text(text)
    return load_config(path)


def test_plugin_model() -> None:
    async def run(ctx: ServiceContext) -> None:
        pass

    spec = ServiceSpec(name="svc", run=run)
    plugin = Plugin(name="plug", services=(spec,))
    assert plugin.services[0].name == "svc"
    assert plugin.config_model is None
    assert plugin.content_keys == ()
    assert plugin.fixups is None


def test_plugin_with_fixups(monkeypatch: pytest.MonkeyPatch) -> None:
    fixup = Fixup("fx-a", "T", lambda: True, lambda: None)
    plugin = Plugin(name="plug", fixups=lambda ctx: [fixup])
    patch_eps(monkeypatch, {"plug": FakeEP("plug", plugin)})
    loaded = load_plugins(["plug"])[-1]
    assert loaded.fixups(None) == [fixup]


def test_load_order(monkeypatch: pytest.MonkeyPatch) -> None:
    eps = {n: FakeEP(n, Plugin(name=n)) for n in ("a", "b")}
    patch_eps(monkeypatch, eps)
    assert [p.name for p in load_plugins(["b", "a"])] == ["monitor", "tasks", "metrics", "b", "a"]


@pytest.mark.parametrize(
    ("eps", "names", "match"),
    [
        ({"a": Plugin(name="a")}, ["x", "y"], "x, y.*установлены: a"),
        ({"a": Plugin(name="a")}, ["a", "a"], "Повтор"),
        ({"tasks": Plugin(name="tasks")}, ["tasks"], "Повтор"),
        ({"a": object()}, ["a"], "не вернула Plugin"),
        ({"a": Plugin(name="b")}, ["a"], "не совпадает"),
    ],
)
def test_load_errors(
    monkeypatch: pytest.MonkeyPatch, eps: dict[str, object], names: list[str], match: str
) -> None:
    patch_eps(monkeypatch, {n: FakeEP(n, v) for n, v in eps.items()})
    with pytest.raises(PluginError, match=match):
        load_plugins(names)


def write_content(tmp_path: Path, text: str) -> ContentStore:
    root = tmp_path / "content"
    root.mkdir()
    (root / "plug.toml").write_text(text)
    return ContentStore(root)


def test_context_with_model(tmp_path: Path) -> None:
    config = write_config(tmp_path, '[node]\nid = "n1"\n\n[plug]\nkey = "v"\n')
    content = write_content(tmp_path, "a = 1\n")
    plugin = Plugin(name="plug", config_model=PlugModel, content_keys=("plug.a",))
    ctx = make_context(plugin, config, content)
    assert ctx.node_id == "n1"
    assert ctx.data_dir == config.data_dir / "plug"
    assert ctx.config.key == "v"
    assert ctx.content is content
    assert ctx.state_file == config.state_file
    assert ctx.plugin_sections == {}


def test_context_without_model(tmp_path: Path) -> None:
    config = write_config(tmp_path, '[node]\nid = "n2"\n')
    ctx = make_context(Plugin(name="plug"), config, write_content(tmp_path, ""))
    assert ctx.config is None


def test_context_bad_section(tmp_path: Path) -> None:
    config = write_config(tmp_path, '[node]\nid = "n3"\n\n[plug]\nkey = 5\n')
    plugin = Plugin(name="plug", config_model=PlugModel)
    with pytest.raises(ConfigError, match="plug"):
        make_context(plugin, config, write_content(tmp_path, ""))


def test_context_missing_content(tmp_path: Path) -> None:
    config = write_config(tmp_path, '[node]\nid = "n4"\n')
    plugin = Plugin(name="plug", content_keys=("plug.a",))
    with pytest.raises(ContentError, match="plug.a"):
        make_context(plugin, config, write_content(tmp_path, "b = 1\n"))


def test_context_assigned_services_from_config(tmp_path: Path) -> None:
    config = write_config(tmp_path, '[node]\nid = "n5"\nassignments = ["vpn", "monitor@main"]\n')
    plugin = Plugin(name="plug")
    ctx = make_context(plugin, config, write_content(tmp_path, ""))
    assert ctx.assigned_services == frozenset({"vpn", "monitor"})
    assert ctx.assigned("vpn")
    assert ctx.assigned("monitor")
    assert not ctx.assigned("unknown")
    assert ctx.assigned("vpn", "unknown")
    assert ctx.assigned("unknown", "monitor")


def test_context_assigned_services_from_state(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    config = write_config(
        tmp_path,
        f'[node]\nid = "n6"\nstate_path = "{state_path}"\n',
    )
    from sa_home_node.swarm.state import NodeState

    NodeState(assignments=["vpn@backup:standby", "backup"]).save(state_path)
    plugin = Plugin(name="plug")
    ctx = make_context(plugin, config, write_content(tmp_path, ""))
    assert ctx.assigned_services == frozenset({"vpn", "backup"})
    assert ctx.assigned("vpn")
    assert ctx.assigned("backup")
    assert not ctx.assigned("monitor")


def test_context_assigned_services_combined(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    config = write_config(
        tmp_path,
        f'[node]\nid = "n7"\nassignments = ["vpn"]\nstate_path = "{state_path}"\n',
    )
    from sa_home_node.swarm.state import NodeState

    NodeState(assignments=["monitor", "backup@main"]).save(state_path)
    plugin = Plugin(name="plug")
    ctx = make_context(plugin, config, write_content(tmp_path, ""))
    assert ctx.assigned_services == frozenset({"vpn", "monitor", "backup"})
    assert ctx.assigned("vpn", "monitor", "backup")


def test_context_assigned_services_dedup(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    config = write_config(
        tmp_path,
        f'[node]\nid = "n8"\nassignments = ["vpn"]\nstate_path = "{state_path}"\n',
    )
    from sa_home_node.swarm.state import NodeState

    NodeState(assignments=["vpn@other"]).save(state_path)
    plugin = Plugin(name="plug")
    ctx = make_context(plugin, config, write_content(tmp_path, ""))
    assert ctx.assigned_services == frozenset({"vpn"})


def test_load_plugins_does_not_import_aiogram() -> None:
    code = "import sys; from sa_home_node.plugins import load_plugins; load_plugins([]); print('aiogram' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_load_plugins_validates_service_section(monkeypatch: pytest.MonkeyPatch) -> None:
    class CheckConfig(BaseModel):
        socket: str = "./check.sock"

    good_plugin = Plugin(
        name="good",
        sections=(("vpn_check", CheckConfig),),
        services=(spec("svc", endpoint=lambda c: c.socket, section="vpn_check"),),
    )
    bad_plugin = Plugin(
        name="bad",
        services=(spec("svc", endpoint=lambda c: c.socket, section="missing"),),
    )
    patch_eps(monkeypatch, {"good": FakeEP("good", good_plugin), "bad": FakeEP("bad", bad_plugin)})
    load_plugins(["good"])
    with pytest.raises(PluginError, match="необъявленную секцию"):
        load_plugins(["bad"])


def test_context_sees_sections_of_all_plugins(tmp_path: Path) -> None:
    class ReportConfig(BaseModel):
        hour: int = 9

    config = write_config(tmp_path, '[node]\nid = "n5"\n\n[report]\nhour = 21\n')
    host = Plugin(name="host")
    other = Plugin(name="other", sections=(("report", ReportConfig),))
    ctx = make_context(host, config, write_content(tmp_path, ""), plugins=(host, other))
    assert ctx.sections == {}
    assert ctx.plugin_sections["report"].hour == 21


async def test_power_blockers_receive_context_of_their_plugin() -> None:
    async def busy_with(ctx: object) -> list[str]:
        return [f"занят: {ctx}"]

    async def holds_disk(ctx: object) -> list[str]:
        return [f"диск: {ctx}"]

    first = Plugin(name="first", power_blockers=(busy_with, holds_disk))
    second = Plugin(name="second", power_blockers=(busy_with,))
    quiet = Plugin(name="quiet")
    contexts = {"first": "контекст first", "second": "контекст second", "quiet": "контекст quiet"}

    blockers = bind_power_blockers([first, second, quiet], contexts)

    assert [await blocker() for blocker in blockers] == [
        ["занят: контекст first"],
        ["диск: контекст first"],
        ["занят: контекст second"],
    ]
