from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from sa_home_node.config import NodeConfig
from sa_home_node.proto.describe import ActionParam, ActionSpec
from sa_home_node.proto.wire import (
    ERR_BAD_REQUEST,
    MSG_COMMAND,
    MSG_GET_STATE,
    ProtoError,
)
from sa_home_node.services.periodic import PEER_ERRORS, Periodic, request_peer
from sa_home_node.swarm.router import NodeRouter
from sa_home_node.swarm.service import NodeService

log = logging.getLogger(__name__)

POLL_INTERVAL_S = 30.0
PEER_TIMEOUT_S = 10.0
INSTALL_TIMEOUT_S = 300.0

ACTION_GET_PLUGIN_WHEEL = "get_plugin_wheel"


class PluginsDistSection(BaseModel):
    source: bool = False
    offline: bool = False


def plugins_dist_section(cfg: NodeConfig) -> PluginsDistSection:
    return cfg.section("plugins_dist", PluginsDistSection)


def _wheels_dir(cfg: NodeConfig) -> Path:
    return cfg.path.parent / "wheels"


def _wheels_json(cfg: NodeConfig) -> Path:
    return _wheels_dir(cfg) / "wheels.json"


def _load_records(cfg: NodeConfig) -> list[dict]:
    path = _wheels_json(cfg)
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def _find_record(records: list[dict], package: str, version: str) -> dict | None:
    for r in records:
        if r.get("package") == package and r.get("version") == version:
            return r
    return None


class WheelReplicator(Periodic):
    task_name = "wheel-replicator"
    loop_error = "Репликация колёс: ошибка цикла"

    def __init__(
        self,
        node_id: str,
        cfg: NodeConfig,
        *,
        router: NodeRouter | None = None,
        poll_interval_s: float = POLL_INTERVAL_S,
        run: Callable[..., Awaitable[tuple[int, str, str]]] | None = None,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self._node_id = node_id
        self._cfg = cfg
        self._router = router
        self._poll_interval_s = poll_interval_s
        self._pip_run = run or _default_run
        self._sleep = sleep
        self._installed: set[str] = set()
        self._dist = plugins_dist_section(cfg)
        self._wheels = _wheels_dir(cfg)

    async def start(self) -> None:
        await self._launch()

    def catalog(self) -> dict[str, Any]:
        records = _load_records(self._cfg)
        return {
            "wheels": [
                {"package": r["package"], "version": r["version"], "sha256": r["sha256"]}
                for r in records
            ]
        }

    def state(self) -> dict[str, Any]:
        return {"installed": [{"package": s.split("==")[0], "version": s.split("==")[1]} for s in sorted(self._installed)]}

    async def get_wheel(self, args: dict[str, Any]) -> dict[str, Any]:
        if not self._dist.source:
            raise ProtoError(ERR_BAD_REQUEST, "нет каталога")
        package = str(args.get("package", ""))
        version = str(args.get("version", ""))
        records = _load_records(self._cfg)
        record = _find_record(records, package, version)
        if record is None:
            raise ProtoError(ERR_BAD_REQUEST, f"нет колеса {package}=={version}")
        wheel_path = self._wheels / record["файл"]
        if not wheel_path.is_file():
            raise ProtoError(ERR_BAD_REQUEST, f"нет колеса {package}=={version}")
        wheel_b64 = base64.b64encode(wheel_path.read_bytes()).decode()
        return {
            "package": package,
            "version": version,
            "sha256": record["sha256"],
            "файл": record["файл"],
            "колесо": wheel_b64,
        }

    async def tick(self) -> None:
        if self._router is None:
            return
        if self._dist.offline:
            await self._tick_offline()
            return
        for peer_id, link in list(self._router.peers.items()):
            if not link.alive:
                continue
            state = await self._peer_state(peer_id, link)
            if state is None:
                continue
            dist = state.get("plugins_dist")
            if not isinstance(dist, dict):
                continue
            wheels = dist.get("wheels") or []
            if not isinstance(wheels, list):
                continue
            for w in wheels:
                pkg = w.get("package", "")
                ver = w.get("version", "")
                if not pkg or not ver:
                    continue
                if f"{pkg}=={ver}" in self._installed:
                    continue
                await self._fetch_wheel(peer_id, link, pkg, ver, w.get("sha256", ""))

    async def _tick_offline(self) -> None:
        if self._router is None:
            return
        for peer_id, link in list(self._router.peers.items()):
            if not link.alive:
                continue
            state = await self._peer_state(peer_id, link)
            if state is None:
                continue
            dist = state.get("plugins_dist")
            if not isinstance(dist, dict):
                continue
            wheels = dist.get("wheels") or []
            if not isinstance(wheels, list):
                continue
            needed = [
                w for w in wheels
                if w.get("package") and w.get("version")
                and f"{w['package']}=={w['version']}" not in self._installed
            ]
            if not needed:
                continue
            all_ok = True
            for w in needed:
                pkg = w["package"]
                ver = w["version"]
                expected_sha = w.get("sha256", "")
                ok = await self._fetch_wheel_file(peer_id, link, pkg, ver, expected_sha)
                if not ok:
                    all_ok = False
                    break
            if not all_ok:
                continue
            packages = [f"{w['package']}=={w['version']}" for w in needed]
            argv = [
                "pip", "install",
                "--no-index",
                f"--find-links={self._wheels}",
                *packages,
            ]
            code, _stdout, stderr = await self._pip_run(argv, timeout=INSTALL_TIMEOUT_S)
            if code != 0:
                log.error("Репликация колёс: offline установка не удалась: %s", stderr)
                return
            for w in needed:
                self._installed.add(f"{w['package']}=={w['version']}")
                log.info("Репликация колёс: установлено %s==%s", w["package"], w["version"])
            break

    async def _fetch_wheel_file(
        self, peer_id: str, link, package: str, version: str, expected_sha256: str
    ) -> bool:
        payload = {
            "action": ACTION_GET_PLUGIN_WHEEL,
            "args": {"package": package, "version": version},
        }
        try:
            response = await request_peer(link, self._node_id, peer_id, PEER_TIMEOUT_S, MSG_COMMAND, payload)
        except PEER_ERRORS as exc:
            log.warning("Репликация колёс: не удалось забрать %s==%s с %s (%s)", package, version, peer_id, exc)
            return False
        if not response.ok:
            log.warning("Репликация колёс: нода %s отказала в %s==%s", peer_id, package, version)
            return False
        wheel_b64 = response.payload.get("колесо", "")
        sha256 = response.payload.get("sha256", "")
        if not wheel_b64:
            return False
        if expected_sha256 and sha256 != expected_sha256:
            log.warning("Репликация колёс: sha256 не совпал для %s==%s с ноды %s", package, version, peer_id)
            return False
        wheel_bytes = base64.b64decode(wheel_b64)
        actual_sha256 = hashlib.sha256(wheel_bytes).hexdigest()
        if actual_sha256 != sha256:
            log.warning("Репликация колёс: sha256 байтов не совпал для %s==%s", package, version)
            return False
        filename = response.payload.get("файл", f"{package}-{version}-py3-none-any.whl")
        self._wheels.mkdir(parents=True, exist_ok=True)
        wheel_path = self._wheels / filename
        wheel_path.write_bytes(wheel_bytes)
        return True

    async def _fetch_wheel(
        self, peer_id: str, link, package: str, version: str, expected_sha256: str
    ) -> None:
        ok = await self._fetch_wheel_file(peer_id, link, package, version, expected_sha256)
        if not ok:
            return
        records = _load_records(self._cfg)
        record = _find_record(records, package, version)
        if record:
            wheel_path = self._wheels / record["файл"]
        else:
            wheel_path = self._wheels / f"{package}-{version}-py3-none-any.whl"
        code, _stdout, stderr = await self._pip_run(
            ["pip", "install", str(wheel_path)],
            timeout=INSTALL_TIMEOUT_S,
        )
        if code != 0:
            log.error("Репликация колёс: установка %s==%s не удалась: %s", package, version, stderr)
            return
        self._installed.add(f"{package}=={version}")
        log.info("Репликация колёс: установлено %s==%s с ноды %s", package, version, peer_id)

    async def _peer_state(self, peer_id: str, link) -> dict | None:
        try:
            response = await request_peer(link, self._node_id, peer_id, PEER_TIMEOUT_S, MSG_GET_STATE)
        except PEER_ERRORS as exc:
            log.debug("Репликация колёс: нода %s не ответила (%s)", peer_id, exc)
            return None
        return response.payload if response.ok else None


async def _default_run(argv, **kw):
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    timeout = kw.get("timeout")
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.communicate()
        return 1, "", "timeout"
    return proc.returncode or 0, (stdout or b"").decode(errors="replace"), (stderr or b"").decode(errors="replace")


def register_dist(node_service: NodeService, cfg: NodeConfig, *, replicator: WheelReplicator | None = None) -> None:
    dist = plugins_dist_section(cfg)
    if replicator is None:
        replicator = WheelReplicator(cfg.node.id, cfg)

    node_service.state_parts["plugin_wheels"] = replicator.state

    if dist.source:
        node_service.actions.add(
            ActionSpec(
                id=ACTION_GET_PLUGIN_WHEEL,
                title="Получить колесо плагина",
                params=(
                    ActionParam(name="package", title="Пакет"),
                    ActionParam(name="version", title="Версия"),
                ),
            ),
            replicator.get_wheel,
        )
        node_service.state_parts["plugins_dist"] = replicator.catalog
    else:
        node_service.actions.add_hidden(
            ACTION_GET_PLUGIN_WHEEL,
            replicator.get_wheel,
        )
