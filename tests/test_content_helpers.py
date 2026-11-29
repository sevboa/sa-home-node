from pathlib import Path

import pytest

from sa_home_node.content import ContentError, ContentStore

GREET = "Привет, {name}!"
GREET2 = "{name} из {city}, {name}!"
FILE_TEXT = "текст файла\n"


def make(tmp_path: Path) -> ContentStore:
    (tmp_path / "plug.toml").write_text(
        'greet = "Привет, {name}!"\n'
        'greet2 = "{name} из {city}, {name}!"\n'
        'items = ["a", "b"]\n'
        'forms = ["день", "дня", "дней"]\n'
        "a = 1\n"
        "[meta]\n"
        'title = "заголовок"\n'
        "n = 2\n"
        "[tree]\n"
        "c = 2\n"
        "[tree.deep]\n"
        "e = 3\n"
    )
    prompts = tmp_path / "demo" / "prompts"
    prompts.mkdir(parents=True)
    (prompts / "a.md").write_text(FILE_TEXT, encoding="utf-8")
    return ContentStore(tmp_path)


@pytest.fixture
def store(tmp_path: Path) -> ContentStore:
    return make(tmp_path)


def test_text_formats_and_get_raw(store: ContentStore) -> None:
    assert store.text("plug.greet", name="мир") == "Привет, мир!"
    assert store.text("plug.greet", name="мир", extra="лишний") == "Привет, мир!"
    assert store.get("plug.greet") == GREET


def test_text_missing_field(store: ContentStore) -> None:
    with pytest.raises(ContentError, match="plug.greet"):
        store.text("plug.greet")


def test_text_missing_key(store: ContentStore) -> None:
    with pytest.raises(ContentError, match="plug.nope"):
        store.text("plug.nope", name="мир")


def test_seq_and_table(store: ContentStore) -> None:
    assert store.seq("plug.items") == ("a", "b")
    assert store.table("plug.meta") == {"title": "заголовок", "n": 2}


def test_forms(store: ContentStore) -> None:
    assert store.forms("plug.forms") == ("день", "дня", "дней")


@pytest.mark.parametrize(
    ("n", "form"),
    [(1, "день"), (2, "дня"), (5, "дней"), (11, "дней"), (21, "день")],
)
def test_plural(store: ContentStore, n: int, form: str) -> None:
    assert store.plural("plug.forms", n) == form


def test_placeholders(store: ContentStore) -> None:
    assert store.placeholders("plug.greet2") == ["city", "name"]


def test_leaves_sorted(store: ContentStore) -> None:
    assert store.leaves("plug") == [
        "plug.a",
        "plug.forms",
        "plug.greet",
        "plug.greet2",
        "plug.items",
        "plug.meta.n",
        "plug.meta.title",
        "plug.tree.c",
        "plug.tree.deep.e",
    ]
    assert store.leaves("plug.tree.deep") == ["plug.tree.deep.e"]


def test_file_and_file_text(store: ContentStore, tmp_path: Path) -> None:
    assert store.file("demo/prompts/a.md") == tmp_path / "demo" / "prompts" / "a.md"
    assert store.file_text("demo/prompts/a.md") == FILE_TEXT
    (tmp_path / "demo" / "prompts" / "a.md").write_text("другой\n", encoding="utf-8")
    assert store.file_text("demo/prompts/a.md") == FILE_TEXT


@pytest.mark.parametrize("method", ["file", "file_text"])
def test_file_missing(store: ContentStore, method: str) -> None:
    with pytest.raises(ContentError):
        getattr(store, method)("demo/prompts/nope.md")


def test_file_outside(store: ContentStore) -> None:
    with pytest.raises(ContentError):
        store.file("../escape.md")
