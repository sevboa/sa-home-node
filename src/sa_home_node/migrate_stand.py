from __future__ import annotations

import secrets
import shutil
import socket
import tomllib
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel

from sa_home_node.plugins import Plugin
from sa_home_node.toml_emit import toml_tables

LISTEN_LOCAL = "127.0.0.1"
TELEGRAM_SECTION = "telegram"
TOKEN_KEY = "token"
SWARM_DROP = ("join", "discovery", "nodes")
PORT_SUFFIX = "_port"
URL_SUFFIX = "_public_url"
SNAPSHOT_SKIP = ("config.toml", "manifest.json")


class StandError(Exception):
    pass


def _free_port(taken: int) -> int:
    for _ in range(16):
        with socket.socket() as sock:
            sock.bind((LISTEN_LOCAL, 0))
            port = sock.getsockname()[1]
        if port != taken:
            return port
    return port


def _section_models(plugins: Sequence[Plugin]) -> dict[str, type[BaseModel]]:
    models: dict[str, type[BaseModel]] = {}
    for plugin in plugins:
        if plugin.config_model is not None:
            models.setdefault(plugin.name, plugin.config_model)
        for name, model in plugin.sections:
            models.setdefault(name, model)
    return models


def _blank_secrets(raw: dict, plugins: Sequence[Plugin]) -> None:
    for plugin in plugins:
        names = {name for name, _ in plugin.sections}
        if plugin.config_model is not None:
            names.add(plugin.name)
        for name in names:
            section = raw.get(name)
            if isinstance(section, dict):
                for field in plugin.stand_secrets:
                    if field in section:
                        section[field] = ""


def _blank_telegram(raw: dict) -> None:
    section = raw.get(TELEGRAM_SECTION)
    if isinstance(section, dict) and TOKEN_KEY in section:
        section[TOKEN_KEY] = ""


def _local_ports(raw: dict, models: dict[str, type[BaseModel]]) -> None:
    for name, section in raw.items():
        model = models.get(name)
        if model is None or not isinstance(section, dict):
            continue
        ports: dict[str, int] = {}
        for field in model.model_fields:
            if not str(field).endswith(PORT_SUFFIX):
                continue
            ports[field] = _free_port(section.get(field, 0))
            section[field] = ports[field]
        for field in model.model_fields:
            if not str(field).endswith(URL_SUFFIX) or field not in section:
                continue
            port = ports.get(field[: -len(URL_SUFFIX)] + PORT_SUFFIX)
            if port is not None:
                section[field] = f"http://{LISTEN_LOCAL}:{port}"


def stand_config(snapshot: Path, workdir: Path, plugins: Sequence[Plugin] = ()) -> str:
    snapshot = Path(snapshot)
    config = snapshot / "config.toml"
    if not config.is_file():
        raise StandError(f"Файл конфига снапшота не найден: {config}")
    with config.open("rb") as f:
        raw = tomllib.load(f)
    node = raw.get("node")
    if not isinstance(node, dict):
        raise StandError(f"В конфиге снапшота нет секции [node]: {config}")
    node["id"] = f"stand-{node['id']}"
    node["listen"] = []
    node["data_dir"] = str(workdir)
    node["socket"] = str(workdir / Path(node.get("socket", "node.sock")).name)
    node["state_path"] = str(workdir / Path(node.get("state_path", "node-state.json")).name)
    swarm = raw.get("swarm")
    if isinstance(swarm, dict):
        swarm["token"] = secrets.token_urlsafe(32)
        for key in SWARM_DROP:
            swarm.pop(key, None)
    _blank_telegram(raw)
    _blank_secrets(raw, plugins)
    _local_ports(raw, _section_models(plugins))
    return "\n".join(toml_tables(name, values) for name, values in raw.items())


def deploy_stand(
    config_path: Path, workdir: Path, plugins: Sequence[Plugin], executable: str, *, force: bool
) -> None:
    config_path = Path(config_path)
    snapshot = config_path.parent
    workdir = Path(workdir)
    if workdir.exists() and any(workdir.iterdir()) and not force:
        raise StandError(f"{workdir} не пуст — не трогаю (передай --force, чтобы переписать)")
    workdir.mkdir(parents=True, exist_ok=True)
    for item in snapshot.iterdir():
        if item.name in SNAPSHOT_SKIP:
            continue
        target = workdir / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)
    config = workdir / "config.toml"
    config.write_text(stand_config(snapshot, workdir, plugins), encoding="utf-8")
    print(f"Записан {config}")
    print(f"Снимок {snapshot} развёрнут в {workdir}")
    print(f"\nЗапуск вручную: {executable} run --config {config}")
    print(f"Управление нодой: {executable} ctl status --config {config}")
