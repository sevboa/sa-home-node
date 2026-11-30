from __future__ import annotations

import datetime
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, get_args

from pydantic import BaseModel

from sa_home_node.backup.config import BackupConfig
from sa_home_node.config import NodeSection
from sa_home_node.plugins import Plugin
from sa_home_node.swarm.config import SwarmSection

NODE_ADD_KEYS = ("plugins", "content_dir")
CORE_SECTIONS: dict[str, type[BaseModel]] = {
    "node": NodeSection,
    "swarm": SwarmSection,
    "backup": BackupConfig,
}

UNIT_NAME = "sa-home-node.service"
UNIT_DIR = Path(".config/systemd/user")
PATH_ENV_TAIL = ":/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
EXEC_START_PRE = "/bin/sh -c 'until getent hosts api.telegram.org >/dev/null 2>&1; do sleep 3; done'"


def _installed_working_dir(home: Path) -> str | None:
    path = home / UNIT_DIR / UNIT_NAME
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("WorkingDirectory="):
            return line[len("WorkingDirectory=") :]
    return None


def unit(config_path: Path, write: bool, executable: str) -> str:
    config_path = Path(config_path).resolve()
    home = Path.home()
    working_dir = _installed_working_dir(home) or str(config_path.parent)
    lines = [
        "[Unit]",
        "Description=sa-home-node (нода: супервизор monitor и telegram-bot)",
        "After=network.target",
        "",
        "[Service]",
        "Type=simple",
        f"WorkingDirectory={working_dir}",
        f"ExecStartPre={EXEC_START_PRE}",
        f"ExecStart={executable} run --config {config_path}",
        "Restart=on-failure",
        "RestartSec=5",
        "TimeoutStartSec=300",
        "KillSignal=SIGTERM",
        "TimeoutStopSec=150",
        f"Environment=PATH={home / '.local/bin'}{PATH_ENV_TAIL}",
        "",
        "[Install]",
        "WantedBy=default.target",
    ]
    text = "\n".join(lines) + "\n"
    if write:
        target = home / UNIT_DIR / UNIT_NAME
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            stamp = datetime.date.today().isoformat()
            (target.parent / f".bak-{stamp}-{UNIT_NAME}").write_text(
                target.read_text(encoding="utf-8"), encoding="utf-8"
            )
        target.write_text(text, encoding="utf-8")
    return text


@dataclass(frozen=True)
class CheckReport:
    assignments: list[tuple[str, str | None]]
    sections: list[tuple[str, str | None]]
    unknown_keys: list[str]
    add_to_node: list[str]

    @property
    def clean(self) -> bool:
        return (
            not self.unknown_keys
            and all(owner is not None for _, owner in self.sections)
            and all(spec is not None for _, spec in self.assignments)
        )


def _list_item(annotation: Any) -> type[BaseModel] | None:
    args = get_args(annotation)
    if len(args) == 1 and isinstance(args[0], type) and issubclass(args[0], BaseModel):
        return args[0]
    return None


def _model_annotation(annotation: Any) -> type[BaseModel] | None:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    return None


def _unknown(data: dict, model: type[BaseModel], prefix: str) -> list[str]:
    lost: list[str] = []
    for key, value in data.items():
        info = model.model_fields.get(key)
        if info is None:
            lost.append(f"{prefix}{key}")
            continue
        anno = info.annotation
        if isinstance(value, dict) and _model_annotation(anno) is not None:
            lost.extend(_unknown(value, anno, f"{prefix}{key}."))
        elif isinstance(value, list):
            item_model = _list_item(anno)
            for i, item in enumerate(value):
                if isinstance(item, dict) and item_model is not None:
                    lost.extend(_unknown(item, item_model, f"{prefix}{key}[{i}]."))
    return lost


def check(raw: dict, plugins: Sequence[Plugin]) -> CheckReport:
    models: dict[str, type[BaseModel] | None] = dict(CORE_SECTIONS)
    for plugin in plugins:
        if plugin.config_model is not None:
            models.setdefault(plugin.name, plugin.config_model)
        models.update({name: model for name, model in plugin.sections})
    specs = {(plugin.name, spec.name) for plugin in plugins for spec in plugin.services}

    node = raw.get("node") or {}
    assignments: list[tuple[str, str | None]] = []
    for name in (node.get("assignments") or []) if isinstance(node, dict) else []:
        base = name.split("@", 1)[0]
        owner = next(((p, s) for p, s in specs if s == base), None)
        assignments.append((base, owner[0] if owner is not None else None))

    sections: list[tuple[str, str | None]] = []
    unknown_keys: list[str] = []
    for name, value in raw.items():
        if name in CORE_SECTIONS:
            continue
        owner = next((plugin.name for plugin in plugins if name in plugin_section_names(plugin)), None)
        sections.append((name, owner))
        model = models.get(name)
        if isinstance(value, dict):
            if model is not None:
                unknown_keys.extend(_unknown(value, model, f"{name}."))
            else:
                unknown_keys.extend(f"{name}.{key}" for key in value)
    if isinstance(node, dict):
        unknown_keys.extend(_unknown(node, NodeSection, "node."))
    for name, model in CORE_SECTIONS.items():
        if name != "node" and isinstance(raw.get(name), dict):
            unknown_keys.extend(_unknown(raw[name], model, f"{name}."))
    add_to_node = (
        [key for key in NODE_ADD_KEYS if key not in node] if isinstance(node, dict) else list(NODE_ADD_KEYS)
    )
    return CheckReport(
        assignments=assignments,
        sections=sections,
        unknown_keys=unknown_keys,
        add_to_node=add_to_node,
    )


def plugin_section_names(plugin: Plugin) -> set[str]:
    names = {name for name, _ in plugin.sections}
    if plugin.config_model is not None:
        names.add(plugin.name)
    return names
