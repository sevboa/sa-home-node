from pathlib import Path

import pytest

from sa_home_node.content import ContentError, ContentStore


def make(tmp_path: Path, name: str, text: str) -> ContentStore:
    (tmp_path / f"{name}.toml").write_text(text)
    return ContentStore(tmp_path)


def make_depth(tmp_path: Path) -> ContentStore:
    (tmp_path / "plug.toml").write_text('name = "v"\ncount = 2\n')
    demo = tmp_path / "plug" / "demo"
    demo.mkdir(parents=True)
    (demo / "cellar.toml").write_text('intro = "i"\nmeta = { x = 1 }\n')
    nested = demo / "nested"
    nested.mkdir()
    (nested / "leaf.toml").write_text('deep = "d"\n')
    return ContentStore(tmp_path)


def test_flat_key_as_before(tmp_path: Path) -> None:
    store = make(tmp_path, "plug", 'name = "v"\ncount = 2\n')
    assert store.get("plug.name") == "v"
    assert store.get("plug.count") == 2
    assert store.get("plug.missing") is None
    assert store.get("plug.missing", 5) == 5
    assert "plug.name" in store
    assert "plug.missing" not in store


def test_directory_toml_keys(tmp_path: Path) -> None:
    store = make_depth(tmp_path)
    assert store.get("plug.demo.cellar.intro") == "i"
    assert store.get("plug.demo.cellar.meta") == {"x": 1}
    assert store.get("plug.demo.nested.leaf.deep") == "d"
    assert "plug.demo.cellar.intro" in store
    assert "plug.demo.nested.leaf.deep" in store
    assert "plug.demo.nested.leaf.missing" not in store
    store.require(["plug.demo.cellar.intro", "plug.demo.nested.leaf.deep"])


def test_deep_key(tmp_path: Path) -> None:
    store = make_depth(tmp_path)
    assert store.get("plug.demo.nested.leaf.deep") == "d"
    assert "plug.demo.nested.leaf.deep" in store
    assert store.get("plug.demo.nested.leaf.missing") is None


def test_table_key_returns_whole_table(tmp_path: Path) -> None:
    store = make_depth(tmp_path)
    assert store.get("plug.demo.cellar") == {"intro": "i", "meta": {"x": 1}}
    assert "plug.demo.cellar" in store


def test_conflict_two_sources(tmp_path: Path) -> None:
    (tmp_path / "plug.toml").write_text('demo = { cellar = { intro = "dup" } }\n')
    demo = tmp_path / "plug" / "demo"
    demo.mkdir(parents=True)
    (demo / "cellar.toml").write_text('intro = "i"\n')
    store = ContentStore(tmp_path)
    with pytest.raises(ContentError, match="demo/cellar.toml") as e:
        store.get("plug.demo.cellar.intro")
    assert "plug.toml" in str(e.value)


def test_directory_only_plugin(tmp_path: Path) -> None:
    scenes = tmp_path / "plug" / "scenes"
    scenes.mkdir(parents=True)
    (scenes / "cellar.toml").write_text('intro = "i"\n')
    store = ContentStore(tmp_path)
    assert store.get("plug.scenes.cellar.intro") == "i"
    assert store.leaves("plug") == ["plug.scenes.cellar.intro"]
