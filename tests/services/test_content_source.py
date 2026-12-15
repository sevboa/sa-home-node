import base64
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from support import Clock, Collector, FakeSlot, slot_factory, spec, table

from sa_home_node.content import ContentStore
from sa_home_node.proto.actions import ActionTable
from sa_home_node.proto.wire import MSG_GET_STATE, Envelope, ProtoError, make_response
from sa_home_node.services.supervisor import Supervisor

TOML_A = 'greeting = "Привет!"\nmenu = ["a", "b"]\n'.encode()
TOML_B = 'title = "Заголовок"\n'.encode()
NESTED_TOML = 'sub = "вложено"\n'.encode()
BIN_DATA = b"ABCDEFGH"

TABLE = table(spec("svc", instanced=True, satellites=(".extra",)), spec("plain"))


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write(root: Path, rel: str, data: bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def build(
    tmp_path: Path,
    *texts: str,
    peers: dict | None = None,
    running: tuple[str, ...] = (),
    **kw,
) -> tuple:
    slots: dict[str, FakeSlot] = {}
    events = Collector()
    root = tmp_path / "content"
    root.mkdir()
    store = ContentStore(root)
    supervisor = Supervisor(texts, TABLE, slot_factory(slots, running))
    router = SimpleNamespace(peers=peers) if peers is not None else None
    from sa_home_node.services.content_replication import ContentReplicator

    rep = ContentReplicator(
        "node-a",
        root,
        source=False,
        store=store,
        supervisor=supervisor,
        router=router,
        emit=events,
        sleep=Clock().sleep,
        **kw,
    )
    return rep, store, slots, events, root


def test_content_entries_returns_toml_and_nested(tmp_path: Path) -> None:
    rep, _, _, _, root = build(tmp_path)
    write(root, "a.toml", TOML_A)
    write(root, "b.toml", TOML_B)
    write(root, "sub/c.toml", NESTED_TOML)
    entries = rep.content_entries()
    paths = {e["path"] for e in entries}
    assert "a.toml" in paths
    assert "b.toml" in paths
    assert "sub/c.toml" in paths
    for entry in entries:
        assert "key" in entry
        assert "hash" in entry
        assert entry["hash"] == sha256_hex(
            (root / entry["path"]).read_bytes()
        )


async def test_get_content_file_serves_by_offset_length(tmp_path: Path) -> None:
    rep, _, _, _, root = build(tmp_path)
    write(root, "chunk.bin", BIN_DATA)
    result = await rep.get_content_file({"path": "chunk.bin", "offset": 2, "length": 3})
    assert base64.b64decode(result["data_b64"]) == b"CDE"
    assert result["eof"] is False
    result2 = await rep.get_content_file({"path": "chunk.bin", "offset": 6, "length": 10})
    assert base64.b64decode(result2["data_b64"]) == b"GH"
    assert result2["eof"] is True


async def test_get_content_file_rejects_dotdot(tmp_path: Path) -> None:
    rep, _, _, _, root = build(tmp_path)
    write(root, "safe.toml", TOML_A)
    with pytest.raises(ProtoError):
        await rep.get_content_file({"path": "../secret.toml", "offset": 0, "length": 100})


async def test_get_content_file_rejects_absolute(tmp_path: Path) -> None:
    rep, _, _, _, root = build(tmp_path)
    write(root, "safe.toml", TOML_A)
    with pytest.raises(ProtoError):
        await rep.get_content_file({"path": "/etc/passwd", "offset": 0, "length": 100})


class FakePeerLink:
    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.alive = True
        self.asked: list[str] = []

    async def forward(self, env: Envelope) -> Envelope:
        from sa_home_node.services.content_replication import (
            ACTION_GET_CONTENT_FILE,
            CONTENT_FILES,
        )

        if env.type == MSG_GET_STATE:
            self.asked.append("get_state")
            entries = [
                {"key": p, "path": p, "hash": sha256_hex(d)}
                for p, d in self.files.items()
            ]
            return make_response(env, {CONTENT_FILES: entries})
        self.asked.append(ACTION_GET_CONTENT_FILE)
        args = env.payload["args"]
        path = args["path"]
        data = self.files.get(path, b"")
        offset, length = args["offset"], args["length"]
        chunk = data[offset : offset + length]
        return make_response(
            env,
            {
                "data_b64": base64.b64encode(chunk).decode(),
                "eof": offset + len(chunk) >= len(data),
            },
        )


async def test_pull_file_rejects_dotdot_path(tmp_path: Path) -> None:
    rep, _, _, _, _ = build(tmp_path)
    peer_link = FakePeerLink({"safe.toml": TOML_A})
    router = SimpleNamespace(peers={"node-b": peer_link})
    rep._router = router
    with pytest.raises((ProtoError, ValueError)):
        await rep._pull_file("node-b", peer_link, "../evil.toml", "fakehash")


async def test_pull_file_rejects_absolute_path(tmp_path: Path) -> None:
    rep, _, _, _, _ = build(tmp_path)
    peer_link = FakePeerLink({"safe.toml": TOML_A})
    router = SimpleNamespace(peers={"node-b": peer_link})
    rep._router = router
    with pytest.raises((ProtoError, ValueError)):
        await rep._pull_file("node-b", peer_link, "/etc/shadow", "fakehash")


async def test_get_content_file_runs_through_action_table(tmp_path: Path) -> None:
    rep, _, _, _, root = build(tmp_path)
    write(root, "chunk.bin", BIN_DATA)
    table = ActionTable()
    table.add_hidden("get_content_file", rep.get_content_file)
    result = await table.run("get_content_file", {"path": "chunk.bin", "offset": 0, "length": 2})
    assert base64.b64decode(result["data_b64"]) == b"AB"
