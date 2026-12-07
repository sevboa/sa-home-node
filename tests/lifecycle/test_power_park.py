from __future__ import annotations

import asyncio
from typing import Any

import pytest
from support import Clock, wait_for

from sa_home_node import host
from sa_home_node.lifecycle.power import (
    RESTART_DEFER_MAX_S,
    RESTART_DEFER_POLL_S,
    register_power,
)
from sa_home_node.proto.wire import MSG_COMMAND, MSG_DESCRIBE, Envelope, make_response
from sa_home_node.swarm.router import NodeRouter
from sa_home_node.swarm.service import NodeService

PARK = "wake"


class FakeHost:
    def power_argv(self, action: str) -> list[str]:
        return ["fake-power", action]


class ParkService:
    def __init__(
        self,
        name: str,
        *,
        park: str | None = None,
        fail_describe: bool = False,
        fail_command: bool = False,
    ) -> None:
        self.name = name
        self.alive = True
        self.busy = True
        self.working: bool | None = None
        self.park = park
        self.fail_describe = fail_describe
        self.fail_command = fail_command
        self.describes = 0
        self.commands: list[Envelope] = []

    async def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass

    async def forward(self, env: Envelope) -> Envelope:
        if env.type == MSG_DESCRIBE:
            self.describes += 1
            if self.fail_describe:
                raise RuntimeError("describe сломан")
            payload: dict[str, Any] = {
                "node": "node-a",
                "service": self.name,
                "version": "1",
                "capabilities": [],
                "actions": [],
            }
            if self.park is not None:
                payload["park"] = self.park
            return make_response(env, payload)
        if env.type == MSG_COMMAND:
            self.commands.append(env)
            if self.fail_command:
                raise RuntimeError("команда сломана")
            return make_response(env, {"accepted": True})
        raise AssertionError(env.type)


class FakeCommands:
    async def __call__(self, argv: list[str]) -> tuple[int, str, str]:
        raise AssertionError(argv)


class World:
    def __init__(self, services: list[ParkService] | None = None) -> None:
        self.clock = Clock()
        self.hold = asyncio.Event()
        self.hold.set()
        self.commands = FakeCommands()
        self.restarts = 0
        self.svc = ParkService("svc", park=PARK)
        self.services = {s.name: s for s in (services if services is not None else [self.svc])}
        self.router = NodeRouter("node-a", local_services=dict(self.services))
        self.node_service = NodeService("node-a", kind="workstation", router=self.router)
        register_power(
            self.node_service,
            kind="workstation",
            power_controllable=None,
            request_restart=self.restart,
            router=self.router,
            blockers=(),
            run=self.commands,
            sleep=self.sleep,
        )

    async def sleep(self, delay: float) -> None:
        await self.clock.sleep(delay)
        if delay == RESTART_DEFER_POLL_S:
            await self.hold.wait()

    def restart(self) -> None:
        self.restarts += 1

    async def run(self, action: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self.node_service.run_command(action, args or {})


@pytest.fixture(autouse=True)
def fake_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(host, "current", lambda: FakeHost())


@pytest.fixture
def world() -> World:
    return World()


async def test_deferred_restart_parks_busy_service_and_skips_one_without_park(world: World) -> None:
    world.hold.clear()
    second = ParkService("svc2")
    world.router.local_services["svc2"] = second
    reply = await world.run("restart_node")
    assert reply["parked"] == ["svc"]
    assert reply["deferred"] == ["svc", "svc2"]
    assert reply["message"] == "рестарт отложен до освобождения: svc, svc2"
    assert [e.type for e in world.svc.commands] == [MSG_COMMAND]
    assert world.svc.commands[0].payload == {"action": PARK, "args": {}}
    assert second.describes == 1 and second.commands == []
    world.svc.busy = second.busy = False
    world.hold.set()
    await wait_for(lambda: world.restarts == 1)
    assert len(world.svc.commands) == 1
    assert world.clock.sleeps == [RESTART_DEFER_POLL_S, 1.0]


async def test_deferred_restart_parks_every_busy_service() -> None:
    world = World([ParkService("svc", park=PARK), ParkService("svc2", park=PARK)])
    world.hold.clear()
    reply = await world.run("restart_node")
    assert reply["parked"] == ["svc", "svc2"]
    assert reply["deferred"] == ["svc", "svc2"]
    for svc in world.services.values():
        assert [e.type for e in svc.commands] == [MSG_COMMAND]
        assert svc.commands[0].payload == {"action": PARK, "args": {}}
        assert svc.describes == 1


async def test_deferred_reply_without_park_is_unchanged(world: World) -> None:
    world.svc.park = None
    world.hold.clear()
    reply = await world.run("restart_node")
    assert reply == {
        "deferred": ["svc"],
        "max_wait_s": RESTART_DEFER_MAX_S,
        "message": "рестарт отложен до освобождения: svc",
    }
    assert world.svc.describes == 1
    assert world.svc.commands == []
    world.svc.busy = False
    world.hold.set()
    await wait_for(lambda: world.restarts == 1)
    assert world.restarts == 1


async def test_not_busy_service_with_park_is_not_parked(world: World) -> None:
    world.svc.busy = False
    second = ParkService("svc2")
    world.router.local_services["svc2"] = second
    world.hold.clear()
    reply = await world.run("restart_node")
    assert reply == {
        "deferred": ["svc2"],
        "max_wait_s": RESTART_DEFER_MAX_S,
        "message": "рестарт отложен до освобождения: svc2",
    }
    assert world.svc.describes == 0 and world.svc.commands == []
    second.busy = False
    world.hold.set()
    await wait_for(lambda: world.restarts == 1)
    assert world.restarts == 1


async def test_failed_describe_is_logged_and_wait_continues(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.svc.fail_describe = True
    world.hold.clear()
    reply = await world.run("restart_node")
    assert reply["deferred"] == ["svc"]
    assert "parked" not in reply
    await wait_for(lambda: "describe сломан" in caplog.text)
    assert "describe сломан" in caplog.text
    assert world.svc.commands == []
    world.svc.busy = False
    world.hold.set()
    await wait_for(lambda: world.restarts == 1)
    assert world.restarts == 1


async def test_failed_park_command_is_logged_and_still_reported(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.svc.fail_command = True
    world.hold.clear()
    reply = await world.run("restart_node")
    assert reply["parked"] == ["svc"]
    await wait_for(lambda: "команда сломана" in caplog.text)
    assert "команда сломана" in caplog.text
    assert len(world.svc.commands) == 1
    world.svc.busy = False
    world.hold.set()
    await wait_for(lambda: world.restarts == 1)
    assert world.restarts == 1


async def test_repeat_and_force_send_no_second_park(world: World) -> None:
    world.hold.clear()
    first = await world.run("restart_node")
    assert first["deferred"] == ["svc"]
    assert len(world.svc.commands) == 1
    world.svc.busy = False
    await world.run("restart_node")
    assert len(world.svc.commands) == 1
    forced = await world.run("restart_node", {"force": True})
    assert forced == {"scheduled": "restart_node", "delay_s": 1.0}
    assert len(world.svc.commands) == 1
    await wait_for(lambda: world.restarts == 1)
    assert world.restarts == 1
