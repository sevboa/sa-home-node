from __future__ import annotations

import asyncio
from typing import Any

import pytest
from support import Clock, FakeLocalService, wait_for

from sa_home_node import host
from sa_home_node.lifecycle.power import DRAIN_GRACE_S, DRAIN_POLL_S, IDLE_RECHECK_S, register_power
from sa_home_node.services.events import EVENT_IDLE_POWER_BLOCKED
from sa_home_node.swarm.router import NodeRouter
from sa_home_node.swarm.service import NodeService

NODE_ID = "node-a"
SERVICE_NAME = "svc"


class FakeCommands:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.sessions = False
        self.tmux = ""

    async def __call__(self, argv: list[str]) -> tuple[int, str, str]:
        self.calls.append(argv)
        if argv[:2] == ["loginctl", "list-sessions"]:
            return 0, "1 1000 user seat0\n" if self.sessions else "", ""
        if argv[:2] == ["loginctl", "show-session"]:
            return 0, "Remote=yes\nName=user\nTTY=pts/0\nTimestamp=10:00\n", ""
        if argv[0] == "tmux":
            return 0, self.tmux, ""
        if argv[0] == "fake-power":
            return 0, "", ""
        raise AssertionError(argv)

    def power_calls(self) -> list[list[str]]:
        return [c for c in self.calls if c[0] == "fake-power"]


class FakeHost:
    def power_argv(self, action: str) -> list[str]:
        return ["fake-power", action]


class World:
    def __init__(
        self,
        *,
        idle_poweroff: bool = False,
        busy: bool = True,
        sessions: bool = False,
        tmux: str = "",
        emit: Any = None,
    ) -> None:
        self.clock = Clock()
        self.commands = FakeCommands()
        self.commands.sessions = sessions
        self.commands.tmux = tmux
        self.svc = FakeLocalService(SERVICE_NAME, busy=busy)
        self.router = NodeRouter(NODE_ID, local_services={SERVICE_NAME: self.svc})
        self.node_service = NodeService(NODE_ID, router=self.router)
        self.emit = emit
        register_power(
            self.node_service,
            kind="workstation",
            power_controllable=True,
            request_restart=lambda: None,
            router=self.router,
            run=self.commands,
            sleep=self.sleep,
            idle_poweroff=idle_poweroff,
            emit=emit,
        )

    async def sleep(self, delay: float) -> None:
        await self.clock.sleep(delay)

    async def polls(self, count: int = 3) -> None:
        seen = len(self.clock.sleeps)
        assert await wait_for(lambda: len(self.clock.sleeps) >= seen + count)

    async def finish_work(self) -> None:
        self.node_service.start_drain_watch()
        await self.polls()
        self.svc.busy = False


@pytest.fixture(autouse=True)
def fake_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(host, "current", lambda: FakeHost())


async def test_idle_poweroff_disabled_no_drain_watch() -> None:
    world = World(idle_poweroff=False)
    world.node_service.start_drain_watch()
    assert world.node_service._drain_task is None


async def test_freshly_started_idle_node_stays_on() -> None:
    world = World(idle_poweroff=True, busy=False)
    world.node_service.start_drain_watch()
    await world.polls(20)
    await world.node_service.stop_drain_watch()
    assert world.commands.power_calls() == []


async def test_poweroff_when_services_free() -> None:
    world = World(idle_poweroff=True)
    await world.finish_work()
    assert await wait_for(lambda: world.commands.power_calls() != [])
    await world.node_service.stop_drain_watch()
    assert world.commands.power_calls() == [["fake-power", "poweroff"]]
    assert DRAIN_POLL_S in world.clock.sleeps and DRAIN_GRACE_S in world.clock.sleeps


async def test_session_blocks_poweroff_with_one_event_until_it_ends() -> None:
    events: list[tuple[str, dict]] = []

    async def emit(name: str, payload: dict) -> None:
        events.append((name, payload))

    world = World(idle_poweroff=True, sessions=True, emit=emit)
    await world.finish_work()
    assert await wait_for(lambda: world.clock.sleeps.count(IDLE_RECHECK_S) >= 3)
    assert world.commands.power_calls() == []
    assert [name for name, _ in events] == [EVENT_IDLE_POWER_BLOCKED]
    assert events[0][1]["node"] == NODE_ID
    assert len(events[0][1]["sessions"]) == 1

    world.commands.sessions = False
    assert await wait_for(lambda: world.commands.power_calls() != [])
    await world.node_service.stop_drain_watch()


async def test_new_work_cancels_recheck() -> None:
    world = World(idle_poweroff=True, tmux="work\n")
    await world.finish_work()
    assert await wait_for(lambda: IDLE_RECHECK_S in world.clock.sleeps)
    world.svc.busy = True
    world.commands.tmux = ""
    await world.polls(5)
    await world.node_service.stop_drain_watch()
    assert world.commands.power_calls() == []
