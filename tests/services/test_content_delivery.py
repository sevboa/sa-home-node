import base64
import hashlib
import io
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from support import Clock, Collector, FakeSlot, slot_factory, spec, table

from sa_home_node.content import ContentStore
from sa_home_node.proto.wire import MSG_GET_STATE, Envelope, make_response
from sa_home_node.services.supervisor import Supervisor

GREETING_TOML = 'greeting = "Привет!"\nmenu = ["a", "b"]\n'.encode()
NEW_GREETING_TOML = 'greeting = "Новейший!"\nmenu = ["a", "b"]\n'.encode()
DECOY_TOML = 'greeting = "Подделка!"\nmenu = ["a", "b"]\n'.encode()
TABLE = table(spec("svc", instanced=True, satellites=(".extra",)), spec("plain"))


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write(root: Path, rel: str, data: bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _toml_leaves(node: dict, prefix: str = "") -> list[str]:
    found: list[str] = []
    for name, value in node.items():
        if isinstance(value, dict):
            found.extend(_toml_leaves(value, f"{prefix}.{name}" if prefix else name))
        else:
            found.append(f"{prefix}.{name}" if prefix else name)
    return found


def content_entries(files: dict[str, bytes]) -> list[dict]:
    entries: list[dict] = []
    for path, data in sorted(files.items()):
        digest = sha256_hex(data)
        if path.endswith(".toml"):
            plugin = path.removesuffix(".toml").replace("/", ".")
            table = tomllib.load(io.BytesIO(data))
            if "/" in path:
                entries.append({"key": plugin, "path": path, "hash": digest})
            else:
                entries.extend(
                    {"key": f"{plugin}.{leaf}", "path": path, "hash": digest}
                    for leaf in _toml_leaves(table)
                )
        else:
            entries.append({"key": path, "path": path, "hash": digest})
    return entries


class FakePeer:
    def __init__(
        self,
        files: dict[str, bytes] | None = None,
        *,
        alive: bool = True,
        lie: bool = False,
        state_error: Exception | None = None,
        listing: list | None = None,
        odd: dict | None = None,
    ) -> None:
        self.alive = alive
        self.files = files or {}
        self.lie = lie
        self.state_error = state_error
        self.listing = listing
        self.odd = odd
        self.asked: list[str] = []
        self.served: list[str] = []

    async def forward(self, env: Envelope) -> Envelope:
        from sa_home_node.services.content_replication import (
            ACTION_GET_CONTENT_FILE,
            CONTENT_FILES,
        )

        if self.odd is not None:
            return make_response(env, self.odd)
        if env.type == MSG_GET_STATE:
            self.asked.append("get_state")
            if self.state_error is not None:
                raise self.state_error
            listing = self.listing if self.listing is not None else content_entries(self.files)
            return make_response(env, {CONTENT_FILES: listing})
        assert env.payload["action"] == ACTION_GET_CONTENT_FILE
        self.asked.append(ACTION_GET_CONTENT_FILE)
        args = env.payload["args"]
        path = args["path"]
        data = DECOY_TOML if self.lie else self.files[path]
        offset, length = args["offset"], args["length"]
        chunk = data[offset : offset + length]
        self.served.append(path)
        return make_response(
            env,
            {
                "data_b64": base64.b64encode(chunk).decode(),
                "eof": offset + len(chunk) >= len(data),
            },
        )


def build(
    tmp_path: Path,
    *texts: str,
    peers: dict[str, FakePeer] | None = None,
    running: tuple[str, ...] = (),
    **kw,
) -> tuple:
    slots: dict[str, FakeSlot] = {}
    events, handlers = Collector(), []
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
    return rep, store, slots, events, handlers, root


async def test_edit_reaches_receiver_within_poll_interval(tmp_path: Path) -> None:
    from sa_home_node.services.content_replication import ACTION_GET_CONTENT_FILE

    peer = FakePeer({"demo.toml": NEW_GREETING_TOML})
    rep, store, _, events, _, root = build(tmp_path, "svc@one", peers={"node-b": peer})
    write(root, "demo.toml", GREETING_TOML)
    assert store.get("demo.greeting") == "Привет!"
    await rep.tick()
    assert (root / "demo.toml").read_bytes() == NEW_GREETING_TOML
    assert store.get("demo.greeting") == "Новейший!"
    assert peer.asked == ["get_state", ACTION_GET_CONTENT_FILE, "get_state"]
    assert peer.served == ["demo.toml"]
    assert events.events == []


async def test_foreign_hash_is_not_applied(tmp_path: Path) -> None:
    peer = FakePeer({"demo.toml": NEW_GREETING_TOML}, lie=True)
    rep, store, _, events, _, root = build(tmp_path, "svc@one", peers={"node-b": peer})
    write(root, "demo.toml", GREETING_TOML)
    assert store.get("demo.greeting") == "Привет!"
    await rep.tick()
    assert (root / "demo.toml").read_bytes() == GREETING_TOML
    assert store.get("demo.greeting") == "Привет!"
    assert events.events == []


def unreachable_peers(kind: str) -> dict[str, FakePeer] | None:
    if kind == "no_router":
        return None
    if kind == "no_peer":
        return {}
    return {"node-b": FakePeer({"demo.toml": NEW_GREETING_TOML}, state_error=TimeoutError())}


@pytest.mark.parametrize("kind", ["no_router", "no_peer", "timeout"])
async def test_receiver_without_keeper_connection_works_with_disk(tmp_path: Path, kind: str) -> None:
    rep, store, _, events, _, root = build(tmp_path, "svc@one", peers=unreachable_peers(kind))
    write(root, "demo.toml", GREETING_TOML)
    assert store.get("demo.greeting") == "Привет!"
    await rep.tick()
    assert (root / "demo.toml").read_bytes() == GREETING_TOML
    assert store.get("demo.greeting") == "Привет!"
    assert events.events == []
