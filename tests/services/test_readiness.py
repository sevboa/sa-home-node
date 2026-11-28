from __future__ import annotations

import asyncio


async def test_readiness_mixin_wait_blocks_until_marked():
    from sa_home_node.services.readiness import ReadyMixin

    class Service(ReadyMixin):
        pass

    svc = Service()
    assert not svc.ready.is_set()

    wait_task = asyncio.create_task(svc.wait_ready())
    await asyncio.sleep(0.01)
    assert not wait_task.done()

    svc.ready.set()
    await asyncio.wait_for(wait_task, timeout=0.5)
    assert svc.ready.is_set()

    await svc.wait_ready()
    await asyncio.wait_for(svc.wait_ready(), timeout=0.1)


async def test_readiness_mixin_ready_field_is_asyncio_event():
    from sa_home_node.services.readiness import ReadyMixin

    class Service(ReadyMixin):
        pass

    svc = Service()
    assert isinstance(svc.ready, asyncio.Event)
    assert not svc.ready.is_set()
    svc.ready.set()
    assert svc.ready.is_set()


async def test_readiness_mixin_multiple_waiters():
    from sa_home_node.services.readiness import ReadyMixin

    class Service(ReadyMixin):
        pass

    svc = Service()
    results = []

    async def waiter(idx):
        await svc.wait_ready()
        results.append(idx)

    tasks = [asyncio.create_task(waiter(i)) for i in range(5)]
    await asyncio.sleep(0.01)
    assert all(not t.done() for t in tasks)

    svc.ready.set()
    await asyncio.gather(*tasks)
    assert results == [0, 1, 2, 3, 4]


async def test_readiness_mixin_run_command_waits_for_ready():
    from sa_home_node.services.readiness import ReadyMixin

    class BaseService:
        async def run_command(self, action: str, args: dict) -> dict:
            return {"action": action, "args": args}

    class Service(ReadyMixin, BaseService):
        pass

    svc = Service()
    assert not svc.ready.is_set()

    cmd_task = asyncio.create_task(svc.run_command("test", {"x": 1}))
    await asyncio.sleep(0.01)
    assert not cmd_task.done()

    svc.ready.set()
    result = await asyncio.wait_for(cmd_task, timeout=0.5)
    assert result == {"action": "test", "args": {"x": 1}}
