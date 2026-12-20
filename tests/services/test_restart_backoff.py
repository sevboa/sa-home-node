from __future__ import annotations

import asyncio
import logging

import pytest
from support import Collector

from sa_home_node.content import ContentStore
from sa_home_node.plugins import ServiceContext, ServiceSpec
from sa_home_node.services.events import RUNNING, STOPPED
from sa_home_node.services.inproc import InProcessService
from sa_home_node.services.process import ProcessService
from sa_home_node.services.slot import MAX_RESTART_DELAY_S, STABLE_RUN_S

REAL_SLEEP = asyncio.sleep
BASE_DELAY = 5.0
CRASH_COUNT = 8


def doubling_delays() -> list[float]:
    delays = []
    delay = BASE_DELAY
    for _ in range(CRASH_COUNT):
        delays.append(delay)
        delay = min(delay * 2, MAX_RESTART_DELAY_S)
    return delays


DELAY_LADDER = doubling_delays()


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, delay: float) -> None:
        self.sleeps.append(delay)
        self.now += delay
        await REAL_SLEEP(0)

    async def elapsed(self, seconds: float) -> None:
        self.now += seconds
        await REAL_SLEEP(0)


class FakeTime:
    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock

    def monotonic(self) -> float:
        return self._clock.monotonic()


@pytest.fixture()
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    fake = FakeClock()
    monkeypatch.setattr(asyncio, "sleep", fake.sleep)
    monkeypatch.setattr("sa_home_node.services.slot.time", FakeTime(fake))
    return fake


class FakeProc:
    def __init__(self) -> None:
        self.pid = 4201
        self.returncode: int | None = None
        self._done = asyncio.Event()

    async def wait(self) -> int | None:
        await self._done.wait()
        return self.returncode

    def finish(self, rc: int) -> None:
        self.returncode = rc
        self._done.set()

    def terminate(self) -> None:
        self.finish(0)

    def kill(self) -> None:
        self.finish(9)


class FakeHost:
    def spawn_kwargs(self) -> dict:
        return {}

    def terminate(self, proc: FakeProc) -> None:
        proc.terminate()


class Harness:
    def __init__(self, kind: str, tmp_path, clock: FakeClock, monkeypatch: pytest.MonkeyPatch) -> None:
        self.kind = kind
        self.clock = clock
        self.collector = Collector()
        self.runs = 0
        self.crashing = True
        self.gate = asyncio.Event()
        self.spawned: list[FakeProc] = []
        self.blocked = asyncio.Event()

        async def fake_spawn(*args, **kwargs):
            proc = FakeProc()
            self.spawned.append(proc)
            return proc

        async def run_service(ctx) -> None:
            gate = self.gate = asyncio.Event()
            self.runs += 1
            await gate.wait()
            if self.crashing:
                raise RuntimeError("падение")
            self.blocked.set()
            await asyncio.Event().wait()

        self.run_service = run_service
        if kind == "process":
            monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_spawn)

    def build(self, tmp_path):
        if self.kind == "inproc":
            ctx = ServiceContext(
                node_id="node-a", data_dir=tmp_path / "svc", config=None, content=ContentStore(tmp_path)
            )
            return InProcessService(
                ServiceSpec(name="svc", run=self.run_service), ctx, emit=self.collector, restart_delay_s=BASE_DELAY
            )
        return ProcessService(
            "svc", ["svc.py"], emit=self.collector, host=FakeHost(), restart_delay_s=BASE_DELAY, stop_timeout_s=0.1
        )

    @property
    def current(self) -> FakeProc:
        return self.spawned[-1]

    @property
    def count(self) -> int:
        return self.runs if self.kind == "inproc" else len(self.spawned)

    async def wait_for(self, predicate) -> bool:
        for _ in range(5000):
            if predicate():
                return True
            await REAL_SLEEP(0)
        return predicate()

    async def running(self) -> None:
        assert await self.wait_for(lambda: self.count >= 1)

    async def crash(self, stable: bool = False) -> None:
        await self.running()
        if stable:
            await self.clock.elapsed(STABLE_RUN_S + 10.0)
        before = self.count
        if self.kind == "process":
            self.current.finish(1)
        else:
            self.gate.set()
        assert await self.wait_for(lambda: self.count > before)

    async def block(self) -> None:
        self.crashing = False
        if self.kind == "inproc":
            await self.wait_for(lambda: self.count >= 1)
            self.gate.set()
            assert await self.wait_for(lambda: self.blocked.is_set())


@pytest.fixture(params=["process", "inproc"])
def harness(request, tmp_path, clock, monkeypatch) -> Harness:
    return Harness(request.param, tmp_path, clock, monkeypatch)


async def test_restart_delay_doubles_to_cap(harness: Harness, tmp_path) -> None:
    svc = harness.build(tmp_path)
    await svc.start()
    for _ in range(CRASH_COUNT):
        await harness.crash()
    assert await harness.wait_for(lambda: len(harness.clock.sleeps) >= CRASH_COUNT)
    assert harness.clock.sleeps[:CRASH_COUNT] == DELAY_LADDER
    await svc.stop()


async def test_restart_delay_resets_after_stable_run(harness: Harness, tmp_path) -> None:
    svc = harness.build(tmp_path)
    await svc.start()
    for _ in range(3):
        await harness.crash()
    assert await harness.wait_for(lambda: len(harness.clock.sleeps) >= 3)
    assert harness.clock.sleeps[:3] == DELAY_LADDER[:3]
    await harness.crash(stable=True)
    assert await harness.wait_for(lambda: len(harness.clock.sleeps) >= 4)
    assert harness.clock.sleeps[3] == BASE_DELAY
    await harness.crash()
    assert await harness.wait_for(lambda: len(harness.clock.sleeps) >= 5)
    assert harness.clock.sleeps[4] == DELAY_LADDER[1]
    await svc.stop()


async def test_graceful_stop_does_not_grow_delay(harness: Harness, tmp_path) -> None:
    svc = harness.build(tmp_path)
    await svc.start()
    await harness.crash()
    await harness.crash()
    assert await harness.wait_for(lambda: len(harness.clock.sleeps) >= 2)
    assert harness.clock.sleeps == DELAY_LADDER[:2]
    await harness.block()
    await svc.stop()
    assert harness.clock.sleeps == DELAY_LADDER[:2]
    assert svc.status == STOPPED


async def test_graceful_restart_does_not_grow_delay(harness: Harness, tmp_path) -> None:
    svc = harness.build(tmp_path)
    await svc.start()
    await harness.block()
    await svc.restart()
    assert await harness.wait_for(lambda: harness.count == 2)
    assert harness.clock.sleeps == []
    assert svc.status == RUNNING
    await svc.stop()


async def test_crash_log_shows_next_restart_delay(
    harness: Harness, tmp_path, caplog: pytest.LogCaptureFixture
) -> None:
    svc = harness.build(tmp_path)
    await svc.start()
    with caplog.at_level(logging.WARNING):
        await harness.crash()
        await harness.crash()
        assert await harness.wait_for(lambda: len(harness.clock.sleeps) >= 2)
    next_delay = harness.clock.sleeps[1]
    assert f"перезапуск через {next_delay:.0f} с" in caplog.text
    await svc.stop()
