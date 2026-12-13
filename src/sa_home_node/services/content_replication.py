from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import tomllib
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from sa_home_node.proto.wire import ERR_BAD_REQUEST, MSG_COMMAND, MSG_GET_STATE, Envelope, ProtoError
from sa_home_node.services.events import RUNNING, EventEmitter
from sa_home_node.services.periodic import PEER_ERRORS, Periodic, request_peer
from sa_home_node.services.registry import ServiceTable
from sa_home_node.services.supervisor import Supervisor

log = logging.getLogger(__name__)

EVENT_CONTENT_CHANGED = "content_changed"

ACTION_GET_CONTENT_FILE = "get_content_file"
CONTENT_FILES = "content_files"

POLL_INTERVAL_S = 30.0
PEER_TIMEOUT_S = 10.0


def _value_hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _leaves(table: Mapping[str, object], prefix: tuple[str, ...], found: dict[str, object]) -> None:
    for name, value in table.items():
        if isinstance(value, Mapping):
            _leaves(value, (*prefix, name), found)
        else:
            found[".".join((*prefix, name))] = value


class ContentReplicator(Periodic):
    task_name = "content-replicator"
    loop_error = "Репликация: ошибка цикла контента"

    def __init__(
        self,
        node_id: str,
        root: Path,
        supervisor: Supervisor | None = None,
        table: ServiceTable | None = None,
        *,
        source: bool,
        store: Any = None,
        router: Any = None,
        emit: EventEmitter,
        subscribe: Callable[[Any], None] | None = None,
        poll_interval_s: float = POLL_INTERVAL_S,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self._node_id = node_id
        self._root = root
        self._source = source
        self._supervisor = supervisor
        self._table = table
        self._store = store
        self._router = router
        self._emit = emit
        self._subscribe = subscribe
        self._poll_interval_s = poll_interval_s
        self._sleep = sleep
        self._state: dict[str, tuple[str, str]] | None = None
        self._file_hashes: dict[str, str] = {}

    def _scan(self) -> tuple[dict[str, tuple[str, str]], dict[str, str]]:
        root = self._root
        found: dict[str, tuple[str, str]] = {}
        content: dict[str, str] = {}
        if not root.is_dir():
            return found, content
        for path in sorted(root.rglob("*.toml")):
            rel = path.relative_to(root).as_posix()
            try:
                data = path.read_bytes()
                table = tomllib.load(io.BytesIO(data))
            except (OSError, ValueError) as e:
                log.warning("Репликация: файл контента не прочитан: %s (%s)", path, e)
                continue
            digest = hashlib.sha256(data).hexdigest()
            content[rel] = digest
            if "/" in rel:
                key = rel.removesuffix(".toml").replace("/", ".")
                found[key] = (rel, _value_hash(table))
            else:
                plugin = rel.removesuffix(".toml")
                leaves: dict[str, object] = {}
                _leaves(table, (), leaves)
                for key, value in sorted(leaves.items()):
                    found[f"{plugin}.{key}"] = (rel, _value_hash(value))
        for path in sorted(p for p in root.rglob("*") if p.is_file() and p.suffix != ".toml"):
            rel = path.relative_to(root).as_posix()
            if "/" not in rel:
                continue
            try:
                data = path.read_bytes()
            except OSError as e:
                log.warning("Репликация: файл контента не прочитан: %s (%s)", path, e)
                continue
            digest = hashlib.sha256(data).hexdigest()
            content[rel] = digest
            found[rel] = (rel, digest)
        return found, content

    def content_entries(self) -> list[dict[str, str]]:
        found, content = self._scan()
        entries: list[dict[str, str]] = []
        seen_paths: set[str] = set()
        for key in sorted(found):
            path, _ = found[key]
            if path not in seen_paths:
                seen_paths.add(path)
                entries.append({"key": key, "path": path, "hash": content[path]})
        return entries

    async def get_content_file(self, args: dict[str, Any]) -> dict[str, Any]:
        rel = str(args.get("path", ""))
        full = (self._root / rel).resolve()
        if not full.is_relative_to(self._root.resolve()):
            raise ProtoError(ERR_BAD_REQUEST, f"путь вне каталога контента: {rel}")
        if not full.is_file():
            return {"data_b64": "", "eof": True}
        data = full.read_bytes()
        offset = int(args.get("offset", 0))
        length = int(args.get("length", 0))
        chunk = data[offset:offset + length]
        return {
            "data_b64": base64.b64encode(chunk).decode(),
            "eof": offset + len(chunk) >= len(data),
        }

    async def announce_local_changes(self) -> list[dict]:
        found, content = self._scan()
        if self._state is None:
            self._state = found
            return []
        changed = []
        for key in sorted(set(found) | set(self._state)):
            if key in found:
                path, value = found[key]
                if self._state.get(key) != (path, value):
                    changed.append({"key": key, "path": path, "hash": content[path]})
            else:
                old_path, _ = self._state[key]
                changed.append({"key": key, "path": old_path, "hash": ""})
        self._state = found
        if changed:
            await self._restart_services(changed)
            if self._source:
                await self._emit(EVENT_CONTENT_CHANGED, {"keys": changed, "origin_node": self._node_id})
        return changed

    async def on_event(self, env: Envelope) -> None:
        if env.payload.get("event") != EVENT_CONTENT_CHANGED:
            return
        sender = env.src.node if env.src else ""
        if sender == self._node_id:
            return
        data = env.payload.get("data", {})
        keys = data.get("keys", [])
        if not keys:
            return
        await self._restart_services(keys)

    async def _restart_services(self, keys: list[dict]) -> None:
        if self._supervisor is None or self._table is None:
            return
        changed_plugins: set[str] = set()
        for entry in keys:
            key = entry.get("key", "")
            plugin = key.split(".")[0] if "." in key else ""
            if plugin:
                changed_plugins.add(plugin)
        restarted: set[str] = set()
        for slot in self._supervisor.services.values():
            if slot.name in restarted:
                continue
            spec = self._table.spec(slot.assignment.service)
            if spec is None:
                continue
            plugin = self._table.plugin_of(slot.assignment.service)
            if plugin is None or plugin.name not in changed_plugins:
                continue
            if slot.assignment.standby or slot.status != RUNNING:
                continue
            await slot.restart()
            restarted.add(slot.name)

    async def sync_from_peers(self) -> None:
        if self._router is None:
            return
        for peer_id, link in list(self._router.peers.items()):
            if not link.alive:
                continue
            await self._sync_one_peer(peer_id, link)

    async def _sync_one_peer(self, peer_id: str, link) -> None:
        try:
            response = await request_peer(
                link, self._node_id, peer_id, PEER_TIMEOUT_S, MSG_GET_STATE
            )
        except PEER_ERRORS:
            return
        if not response.ok:
            return
        listing = response.payload.get(CONTENT_FILES) or []
        if not isinstance(listing, list):
            return
        changed = False
        for entry in listing:
            path = entry.get("path", "")
            remote_hash = entry.get("hash", "")
            if not path or not remote_hash:
                continue
            local_path = self._root / path
            local_hash = self._file_hashes.get(path)
            if local_hash is None and local_path.is_file():
                local_hash = hashlib.sha256(local_path.read_bytes()).hexdigest()
            if local_hash == remote_hash:
                continue
            if await self._pull_file(peer_id, link, path, remote_hash):
                changed = True
        if changed:
            if self._store is not None:
                self._store.reload()
            self._state = None
            await self._sync_one_peer(peer_id, link)

    async def _pull_file(self, peer_id: str, link, path: str, expected_hash: str) -> bool:
        full = (self._root / path).resolve()
        if not full.is_relative_to(self._root.resolve()):
            raise ValueError(f"путь вне каталога контента: {path}")
        parts: list[bytes] = []
        offset = 0
        try:
            while True:
                payload = {
                    "action": ACTION_GET_CONTENT_FILE,
                    "args": {"path": path, "offset": offset, "length": 700 * 1024},
                }
                response = await request_peer(
                    link, self._node_id, peer_id, PEER_TIMEOUT_S, MSG_COMMAND, payload
                )
                if not response.ok:
                    log.warning("Репликация: нода %s отказала в файле %s", peer_id, path)
                    return False
                chunk_data = base64.b64decode(response.payload.get("data_b64", ""))
                if not chunk_data:
                    break
                parts.append(chunk_data)
                offset += len(chunk_data)
                if response.payload.get("eof"):
                    break
        except PEER_ERRORS:
            log.warning("Репликация: не удалось забрать %s с ноды %s", path, peer_id)
            return False
        data = b"".join(parts)
        if hashlib.sha256(data).hexdigest() != expected_hash:
            log.warning("Репликация: файл %s с ноды %s не прошёл проверку хеша", path, peer_id)
            return False
        full = self._root / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(data)
        self._file_hashes[path] = expected_hash
        return True

    async def tick(self) -> None:
        await self.announce_local_changes()
        await self.sync_from_peers()

    async def start(self) -> None:
        if self._subscribe is not None:
            self._subscribe(self.on_event)
        await self._launch()
