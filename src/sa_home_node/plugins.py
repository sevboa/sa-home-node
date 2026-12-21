from __future__ import annotations

import argparse
import functools
import importlib
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from sa_home_node.backup.spec import BackupSpec
from sa_home_node.config import NodeConfig
from sa_home_node.content import ContentStore
from sa_home_node.fixups.core import Fixup, FixupContext
from sa_home_node.metrics.spec import DashboardSpec, ScrapeJobSpec
from sa_home_node.monitor.providers import SensorProvider
from sa_home_node.proto.actions import NodeAction
from sa_home_node.proto.endpoints import Endpoint
from sa_home_node.proto.server import ServiceHandler
from sa_home_node.services.assignments import effective_assignments
from sa_home_node.services.instances import InstanceMeta
from sa_home_node.swarm.config import swarm_section
from sa_home_node.swarm.node import SwarmApi
from sa_home_node.swarm.state import NodeState
from sa_home_node.tasks.kinds import TaskKind

ENTRY_POINT_GROUP = "sa_home_node.plugins"
LAZY_FIELDS = frozenset({"bot", "fixups", "backup", "scrape_jobs", "dashboards", "ctl_commands"})


class PluginError(RuntimeError):
    pass


class ServiceFenced(RuntimeError):
    pass


@dataclass(frozen=True)
class ServiceContext:
    node_id: str
    data_dir: Path
    config: BaseModel | None
    content: ContentStore
    swarm: SwarmApi | None = None
    instance: str = ""
    package_path: Path | None = None
    node_kind: str = ""
    sections: Mapping[str, BaseModel] = field(default_factory=dict)
    plugins: tuple[Plugin, ...] = ()
    broadcast: Callable[[str, dict], Awaitable[int]] | None = None
    handler: ServiceHandler | None = None
    node_socket: str = ""
    swarm_token: str = ""
    state_file: Path | None = None
    assigned_services: frozenset[str] = frozenset()
    plugin_sections: Mapping[str, BaseModel] = field(default_factory=dict)
    borrowed_sections: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def assigned(self, *names: str) -> bool:
        return any(name in self.assigned_services for name in names)


@dataclass(frozen=True)
class ServiceSpec:
    name: str
    run: Callable[[ServiceContext], Awaitable[None]]
    handler: Callable[[ServiceContext], ServiceHandler] | None = None
    process: bool = False
    endpoint: Callable[[BaseModel | None], str] | None = None
    assignable: bool = True
    external: bool = False
    singleton: bool = False
    instanced: bool = False
    satellites: tuple[str, ...] = ()
    auto: Callable[[NodeConfig], bool] | None = None
    section: str = ""


@dataclass(frozen=True)
class ReplicationHooks:
    passive: Callable[[str, str], bool] | None = None
    before_announce: Callable[[], Awaitable[object]] | None = None
    on_applied: Callable[[InstanceMeta, bytes], None] | None = None


@dataclass(frozen=True)
class CtlContext:
    config: NodeConfig
    endpoint: Endpoint
    token: str
    call: Callable[[str, str, Mapping[str, object]], Awaitable[Mapping[str, object]]]


@dataclass(frozen=True)
class CtlCommand:
    name: str
    help: str
    run: Callable[[CtlContext, argparse.Namespace], Awaitable[int]]
    add_arguments: Callable[[argparse.ArgumentParser], None] | None = None


@dataclass(frozen=True)
class Plugin:
    name: str
    config_model: type[BaseModel] | None = None
    services: tuple[ServiceSpec, ...] = ()
    content_keys: tuple[str, ...] = ()
    node_actions: tuple[NodeAction, ...] = ()
    power_blockers: tuple[Callable[[ServiceContext], Awaitable[list[str]]], ...] = ()
    replication_hooks: ReplicationHooks | None = None
    fixups: Callable[[FixupContext], Sequence[Fixup]] | str | None = None
    sections: tuple[tuple[str, type[BaseModel]], ...] = ()
    sensor_providers: tuple[Callable[[ServiceContext], SensorProvider], ...] = ()
    backup: BackupSpec | str | None = None
    task_kinds: tuple[TaskKind, ...] = ()
    scrape_jobs: tuple[ScrapeJobSpec, ...] | str = ()
    dashboards: tuple[DashboardSpec, ...] | str = ()
    bot: object | str | None = None
    ctl_commands: tuple[CtlCommand, ...] | str = ()
    content_templates: Mapping[str, frozenset[str]] = field(default_factory=dict)
    stand_secrets: tuple[str, ...] = ()
    borrowed_sections: tuple[str, ...] = ()

    def __getattribute__(self, name: str):
        value = object.__getattribute__(self, name)
        if name in LAZY_FIELDS and isinstance(value, str):
            value = resolve_reference(value)
            object.__setattr__(self, name, value)
        return value


def resolve_reference(reference: str):
    module_name, _, attribute = reference.partition(":")
    return getattr(importlib.import_module(module_name), attribute)


def available() -> dict[str, EntryPoint]:
    return {ep.name: ep for ep in entry_points(group=ENTRY_POINT_GROUP)}


PLUGINS_SEEING_ALL_PLUGINS = frozenset({"bot"})


def plugins_visible_to(owner: str | None) -> str | None:
    return None if owner in PLUGINS_SEEING_ALL_PLUGINS else owner


def load_plugins(names: Iterable[str], *, only: str | None = None) -> list[Plugin]:
    from sa_home_node.metrics.plugin import PLUGIN as METRICS
    from sa_home_node.monitor.plugin import PLUGIN as MONITOR
    from sa_home_node.tasks.plugin import PLUGIN as TASKS

    names = [name for name in names if only is None or name == only]
    from sa_home_node.ctl.cli import builtin_names

    builtins = builtin_names()
    seen: set[str] = {MONITOR.name, TASKS.name, METRICS.name}
    for name in names:
        if name in seen:
            raise PluginError(f"Повтор имени плагина: {name}")
        seen.add(name)
    eps = available()
    seen_commands: set[str] = set()
    unknown = [n for n in names if n not in eps]
    if unknown:
        installed = ", ".join(sorted(eps)) or "нет"
        raise PluginError(f"Плагины не установлены: {', '.join(unknown)}; установлены: {installed}")
    result = [MONITOR, TASKS, METRICS]
    for name in names:
        ep = eps[name]
        plugin = ep.load()
        if not isinstance(plugin, Plugin):
            raise PluginError(f"Точка входа '{name}' не вернула Plugin: {plugin!r}")
        if plugin.name != name:
            raise PluginError(f"Имя плагина не совпадает с точкой входа: {plugin.name!r} != {name!r}")
        for command in plugin.ctl_commands if only is None else ():
            if command.name in builtins:
                raise PluginError(f"Команда {command.name!r} совпадает со встроенной командой ctl")
            if command.name in seen_commands:
                raise PluginError(f"Повтор имени команды плагина: {command.name!r}")
            seen_commands.add(command.name)
        section_names = {name for name, _ in plugin.sections}
        for spec in plugin.services:
            if spec.section and spec.section not in section_names:
                raise PluginError(
                    f"Плагин {name}: служба {spec.name} ссылается на необъявленную секцию "
                    f"{spec.section!r}; объявлены: {', '.join(sorted(section_names)) or 'нет'}"
                )
        result.append(plugin)
    if only is not None:
        return [plugin for plugin in result if plugin.name == only]
    return result


def bind_power_blockers(
    plugins: Sequence[Plugin], contexts: Mapping[str, ServiceContext]
) -> list[Callable[[], Awaitable[list[str]]]]:
    return [
        functools.partial(blocker, contexts[plugin.name])
        for plugin in plugins
        for blocker in plugin.power_blockers
    ]


def make_context(
    plugin: Plugin,
    config: NodeConfig,
    content: ContentStore,
    swarm: SwarmApi | None = None,
    plugins: Sequence[Plugin] = (),
) -> ServiceContext:
    section = None
    if plugin.config_model is not None:
        section = config.section(plugin.name, plugin.config_model)
    content.require(plugin.content_keys, plugin.content_templates)
    state = NodeState.load(config.state_file)
    assigned = frozenset(a.service for a in effective_assignments(config.node.assignments, state.assignments))
    return ServiceContext(
        node_id=config.node.id,
        data_dir=config.data_dir / plugin.name,
        config=section,
        content=content,
        swarm=swarm,
        node_kind=config.node.kind,
        sections={name: config.section(name, model) for name, model in plugin.sections},
        plugins=tuple(plugins),
        node_socket=str(config.socket_path),
        swarm_token=swarm_section(config).token,
        state_file=config.state_file,
        assigned_services=assigned,
        plugin_sections={name: config.section(name, model) for p in plugins for name, model in p.sections},
        borrowed_sections={name: dict(config.sections.get(name) or {}) for name in plugin.borrowed_sections},
    )
