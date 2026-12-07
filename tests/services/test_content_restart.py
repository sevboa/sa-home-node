from typing import Any

from support import Clock, Collector, FakeSlot, slot_factory, spec

from sa_home_node.plugins import Plugin
from sa_home_node.proto.wire import Address, make_event
from sa_home_node.services.content_replication import EVENT_CONTENT_CHANGED, ContentReplicator
from sa_home_node.services.registry import ServiceTable
from sa_home_node.services.supervisor import Supervisor

P1 = 'greeting = "привет"\n'.encode()
P1_NEW = 'greeting = "новый привет"\n'.encode()


def make_table() -> ServiceTable:
    return ServiceTable(
        (
            Plugin(name="p1", services=(spec("svc", instanced=True),)),
            Plugin(name="p2", services=(spec("plain",),)),
        )
    )


def build(
    tmp_path,
    *texts: str,
    source: bool = True,
    running: tuple[str, ...] = (),
    **kw: Any,
) -> tuple[ContentReplicator, dict[str, FakeSlot], Collector]:
    slots: dict[str, FakeSlot] = {}
    events = Collector()
    table_obj = make_table()
    rep = ContentReplicator(
        "node-a",
        tmp_path / "content",
        Supervisor(texts, table_obj, slot_factory(slots, running)),
        table_obj,
        source=source,
        emit=events,
        sleep=Clock().sleep,
        **kw,
    )
    return rep, slots, events


def delivered(*keys: str, origin: str = "node-b") -> Any:
    payload = {
        "keys": [{"key": key, "path": "p1.toml", "hash": "h"} for key in keys],
        "origin_node": origin,
    }
    return make_event(EVENT_CONTENT_CHANGED, payload, src=Address(node=origin, service="node"))


async def test_delivered_edit_restarts_plugin_service_once(tmp_path) -> None:
    rep, slots, _ = build(tmp_path, "svc@one", running=("svc@one",))
    await rep.on_event(delivered("p1.greeting", "p1.menu"))
    assert slots["svc@one"].trace == ["restart"]


async def test_delivered_edit_skips_service_without_changed_keys(tmp_path) -> None:
    rep, slots, _ = build(tmp_path, "svc@one", "plain", running=("svc@one", "plain"))
    await rep.on_event(delivered("p1.greeting"))
    assert slots["plain"].trace == []


async def test_own_event_does_not_restart(tmp_path) -> None:
    rep, slots, _ = build(tmp_path, "svc@one", running=("svc@one",))
    await rep.on_event(delivered("p1.greeting", origin="node-a"))
    assert slots["svc@one"].trace == []


async def test_local_edit_restarts_plugin_service_once(tmp_path) -> None:
    rep, slots, _ = build(tmp_path, "svc@one", running=("svc@one",))
    root = tmp_path / "content"
    root.mkdir(parents=True)
    (root / "p1.toml").write_bytes(P1)
    await rep.announce_local_changes()
    assert slots["svc@one"].trace == []
    (root / "p1.toml").write_bytes(P1_NEW)
    await rep.announce_local_changes()
    assert slots["svc@one"].trace == ["restart"]
    await rep.announce_local_changes()
    assert slots["svc@one"].trace == ["restart"]
