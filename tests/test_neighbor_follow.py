from __future__ import annotations

import pytest

from sa_home_node.proto.describe import ServiceDescription, ServiceInfo
from sa_home_node.proto.server import ProtoServer
from tests.support import wait_for


def nb():
    from sa_home_node import neighbor

    return neighbor


class Recorder:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.fail: set[str] = set()

    async def freeze(self) -> None:
        self.calls.append("freeze")
        if "freeze" in self.fail:
            raise RuntimeError("boom")

    async def thaw(self) -> None:
        self.calls.append("thaw")

    async def night(self, night: bool) -> None:
        self.calls.append(f"night={night}")


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def advance(self, seconds: float) -> None:
        self.t += seconds


def build(freeze_max_s: float = 300.0) -> tuple:
    NeighborGate = nb().NeighborGate
    rec = Recorder()
    clock = Clock()
    gate = NeighborGate(
        freeze=rec.freeze,
        thaw=rec.thaw,
        freeze_max_s=freeze_max_s,
        on_night=rec.night,
        clock=lambda: clock.t,
    )
    return gate, rec, clock


@pytest.fixture
async def llm_server(tmp_path):
    state = {"cpu_tasks": ["live"], "night": True}

    class Service:
        def describe(self):
            return ServiceDescription(info=ServiceInfo(node="n", service="llm", version="0"))

        async def get_state(self):
            return state

        async def run_command(self, action, args):
            return {}

    server = ProtoServer(str(tmp_path / "llm.sock"), Service())
    await server.start()
    yield server, str(tmp_path / "llm.sock")
    await server.stop()


async def test_follow_llm_syncs_state_then_follows_events(llm_server):
    server, socket = llm_server
    gate, rec, _ = build()
    task = nb().start_following(gate, socket)
    assert await wait_for(lambda: rec.calls == ["night=True", "freeze"])
    await server.broadcast_event(nb().EVENT_LLM_CPU_TASK_FINISHED, {nb().LLM_EVENT_TASK_ID: "live"})
    assert await wait_for(lambda: rec.calls[-1] == "thaw")
    await server.broadcast_event(nb().EVENT_LLM_CPU_TASK_STARTED, {nb().LLM_EVENT_TASK_ID: "n1"})
    assert await wait_for(lambda: rec.calls[-1] == "freeze")
    await nb().stop_following(task, gate)
    assert not gate.frozen


async def test_follow_llm_thaws_when_connection_is_lost(llm_server):
    server, socket = llm_server
    gate, _rec, _ = build()
    task = nb().start_following(gate, socket)
    assert await wait_for(lambda: gate.frozen)
    await server.stop()
    assert await wait_for(lambda: not gate.frozen)
    await nb().stop_following(task, gate)
