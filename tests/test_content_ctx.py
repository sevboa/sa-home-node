from pathlib import Path

import pytest

from sa_home_node.config import NodeConfig, NodeSection
from sa_home_node.content import ContentError, ContentStore
from sa_home_node.plugins import Plugin, make_context


def make(tmp_path: Path, name: str, text: str) -> ContentStore:
    (tmp_path / f"{name}.toml").write_text(text)
    return ContentStore(tmp_path)


def config(tmp_path: Path) -> NodeConfig:
    node = NodeSection(
        id="n",
        data_dir=tmp_path,
        content_dir=tmp_path,
        socket=str(tmp_path / "node.sock"),
        state_path=str(tmp_path / "state.json"),
    )
    return NodeConfig(path=tmp_path / "config.toml", node=node, sections={})


def test_missing_key(tmp_path: Path) -> None:
    store = make(tmp_path, "demo", 'hello = "Привет {name}"\n')
    plugin = Plugin(name="demo", content_keys=("demo.hello", "demo.absent"))
    with pytest.raises(ContentError, match=r"demo\.absent"):
        make_context(plugin, config(tmp_path), store)


def test_non_string_value(tmp_path: Path) -> None:
    store = make(tmp_path, "demo", "count = 2\n")
    plugin = Plugin(name="demo", content_keys=("demo.count",), content_templates={"demo.count": frozenset()})
    with pytest.raises(ContentError, match=r"demo\.count"):
        make_context(plugin, config(tmp_path), store)


def test_template_field_not_allowed(tmp_path: Path) -> None:
    store = make(tmp_path, "demo", 'hello = "Привет {name} {surname}"\n')
    plugin = Plugin(
        name="demo",
        content_keys=("demo.hello",),
        content_templates={"demo.hello": frozenset({"name"})},
    )
    with pytest.raises(ContentError, match=r"demo\.hello[\s\S]*surname"):
        make_context(plugin, config(tmp_path), store)


def test_missing_file_key(tmp_path: Path) -> None:
    store = make(tmp_path, "demo", 'hello = "Привет {name}"\n')
    plugin = Plugin(name="demo", content_keys=("demo/prompts/a.md",))
    with pytest.raises(ContentError, match=r"demo/prompts/a\.md"):
        make_context(plugin, config(tmp_path), store)


def test_all_ok(tmp_path: Path) -> None:
    store = make(tmp_path, "demo", 'hello = "Привет {name}"\n')
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "prompts").mkdir()
    (tmp_path / "demo" / "prompts" / "a.md").write_text("файл", encoding="utf-8")
    plugin = Plugin(
        name="demo",
        content_keys=("demo.hello", "demo/prompts/a.md"),
        content_templates={"demo.hello": frozenset({"name"})},
    )
    ctx = make_context(plugin, config(tmp_path), store)
    assert ctx.content is store


def test_one_error_for_all(tmp_path: Path) -> None:
    store = make(tmp_path, "demo", 'hello = "Привет {name} {surname}"\ncount = 2\n')
    plugin = Plugin(
        name="demo",
        content_keys=("demo.absent", "demo.count", "demo.hello"),
        content_templates={"demo.count": frozenset(), "demo.hello": frozenset({"name"})},
    )
    with pytest.raises(ContentError) as err:
        make_context(plugin, config(tmp_path), store)
    text = str(err.value)
    assert "demo.absent" in text
    assert "demo.count" in text
    assert "demo.hello" in text


def test_file_template_fields_checked(tmp_path: Path) -> None:
    store = make(tmp_path, "demo", "")
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "a.md").write_text("{who} и {extra}", encoding="utf-8")
    plugin = Plugin(name="demo", content_templates={"demo/a.md": frozenset({"who"})})
    with pytest.raises(ContentError, match=r"demo/a\.md: лишние поля шаблона: extra"):
        make_context(plugin, config(tmp_path), store)
