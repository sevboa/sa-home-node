from __future__ import annotations

import hashlib
from pathlib import Path

from support import Collector

GREETING_TOML = 'greeting = "Привет!"\nmenu = ["a", "b"]\n'.encode()
NEW_GREETING_TOML = 'greeting = "Новейший!"\nmenu = ["a", "b"]\n'.encode()
EXTRA_TOML = b'extra = "x"\n'
SECTION_TOML = 'intro = "раздел"\n'.encode()
PROMPT = "ответ\n".encode()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write(root: Path, rel: str, data: bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def build(tmp_path: Path, *, source: bool) -> tuple:
    root = tmp_path / "content"
    root.mkdir()
    events = Collector()
    return rep_of(root, events, source), events, root


def rep_of(root: Path, events: Collector, source: bool):
    from sa_home_node.services.content_replication import ContentReplicator

    return ContentReplicator("node-a", root, source=source, emit=events)


async def test_keeper_edit_announces_changed_keys_and_hashes(tmp_path: Path) -> None:
    from sa_home_node.services.content_replication import EVENT_CONTENT_CHANGED

    rep, events, root = build(tmp_path, source=True)
    write(root, "demo.toml", GREETING_TOML)
    write(root, "demo/section.toml", SECTION_TOML)
    write(root, "demo/prompts/answer.md", PROMPT)
    await rep.announce_local_changes()
    assert events.events == []
    write(root, "demo.toml", NEW_GREETING_TOML)
    write(root, "demo/extra.toml", EXTRA_TOML)
    (root / "demo/prompts/answer.md").unlink()
    await rep.announce_local_changes()
    assert [(kind, payload["origin_node"]) for kind, payload in events.events] == [
        (EVENT_CONTENT_CHANGED, "node-a")
    ]
    [(_kind, payload)] = events.events
    assert [(e["key"], e["path"], e["hash"]) for e in payload["keys"]] == [
        ("demo.extra", "demo/extra.toml", sha256_hex(EXTRA_TOML)),
        ("demo.greeting", "demo.toml", sha256_hex(NEW_GREETING_TOML)),
        ("demo/prompts/answer.md", "demo/prompts/answer.md", ""),
    ]


async def test_node_without_source_stays_silent(tmp_path: Path) -> None:
    rep, events, root = build(tmp_path, source=False)
    write(root, "demo.toml", GREETING_TOML)
    await rep.announce_local_changes()
    write(root, "demo.toml", NEW_GREETING_TOML)
    write(root, "demo/extra.toml", EXTRA_TOML)
    await rep.announce_local_changes()
    write(root, "demo/extra.toml", b"")
    await rep.announce_local_changes()
    assert events.events == []


async def test_repeat_poll_without_changes_is_silent(tmp_path: Path) -> None:
    from sa_home_node.services.content_replication import EVENT_CONTENT_CHANGED

    rep, events, root = build(tmp_path, source=True)
    write(root, "demo.toml", GREETING_TOML)
    await rep.tick()
    assert events.events == []
    write(root, "demo.toml", NEW_GREETING_TOML)
    await rep.tick()
    assert [kind for kind, _ in events.events] == [EVENT_CONTENT_CHANGED]
    events.events.clear()
    await rep.tick()
    assert events.events == []
