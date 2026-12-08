from __future__ import annotations

import asyncio
import os
import socket
import tempfile
from types import SimpleNamespace
from typing import Any

TOKEN = "link-token"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class LinkHandler:
    def __init__(self, kit: Any) -> None:
        self.kit = kit
        self.actions = ["echo", "noop"]
        self.delay = 0.0

    def describe(self) -> Any:
        return self.kit.description(self.actions)

    async def get_state(self) -> dict[str, Any]:
        return {"service": "stub", "n": 1}

    async def run_command(self, action: str, args: dict[str, Any]) -> dict[str, Any]:
        if self.delay:
            await asyncio.sleep(self.delay)
        return {"action": action, "args": args}


async def until(check: Any, timeout: float = 5.0) -> bool:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if check():
            return True
        await asyncio.sleep(0.02)
    return False


def failure(exc: BaseException, kit: Any) -> dict[str, Any]:
    return {
        "error": type(exc).__name__,
        "unavailable": isinstance(exc, kit.Unavailable),
        "timeout": isinstance(exc, kit.Timeout),
        "code": getattr(exc, "code", None),
        "head": str(exc).split(":")[0],
    }


async def drive_servicelink(case: dict, kit: Any) -> dict:
    handler = LinkHandler(kit)
    tmp = tempfile.mkdtemp(prefix="bs-link-")
    tcp = case.get("tcp", False)
    port = free_port() if tcp else 0
    endpoint = f"tcp://127.0.0.1:{port}" if tcp else f"unix:{os.path.join(tmp, 'svc.sock')}"
    state = SimpleNamespace(server=None, link=None, proxy=None, events=[], connects=[])

    async def on_event(env: Any) -> None:
        state.events.append(env.payload)

    async def on_connected() -> None:
        state.connects.append(1)
        if case.get("hook_raises"):
            raise RuntimeError("hook")

    trace: list[Any] = []
    try:
        for step in case["steps"]:
            name = step[0]
            result: Any = None
            if name == "start_server":
                state.server = kit.Server(endpoint, handler, token=TOKEN if tcp else "")
                await state.server.start()
                if tcp and state.proxy is None:
                    state.proxy = kit.Proxy("127.0.0.1", port)
                    await state.proxy.start()
            elif name == "stop_server":
                await state.server.stop()
            elif name == "start_link":
                target = state.proxy.endpoint if state.proxy is not None else endpoint
                state.link = kit.Link(
                    target,
                    token=TOKEN if tcp else "",
                    display_name="svc",
                    on_event=on_event,
                    on_connected=on_connected,
                    reconnect_delay=0.05,
                )
                await state.link.start()
            elif name == "stop_link":
                await state.link.stop()
            elif name == "wait_connected":
                result = await until(lambda: state.link.connected)
            elif name == "wait_disconnected":
                result = await until(lambda: not state.link.connected)
            elif name == "connected":
                result = state.link.connected
            elif name == "handler":
                handler.actions = step[1].get("actions", handler.actions)
                handler.delay = step[1].get("delay", handler.delay)
            elif name == "freeze":
                state.proxy.freeze()
            elif name == "unfreeze":
                state.proxy.unfreeze()
            elif name == "broadcast":
                before = len(state.events)
                result = await state.server.broadcast_event(step[1], step[2])
                await until(lambda before=before: len(state.events) > before)
            elif name == "events":
                result = state.events
            elif name == "connects":
                await until(lambda need=step[1]: len(state.connects) >= need)
                result = len(state.connects)
            else:
                try:
                    if name == "get_state":
                        result = {"ok": await state.link.get_state()}
                    elif name == "command":
                        reply = await state.link.command(step[1], step[2], timeout=step[3])
                        result = {"ok": reply}
                    elif name == "describe":
                        description = await state.link.describe()
                        result = None if description is None else [a.id for a in description.actions]
                    else:
                        result = [a.id for a in await state.link.actions()]
                except (kit.Unavailable, kit.ProtoError, ConnectionError, OSError) as exc:
                    result = failure(exc, kit)
            trace.append(result)
    finally:
        if state.link is not None:
            await state.link.stop()
        if state.server is not None:
            await state.server.stop()
        if state.proxy is not None:
            await state.proxy.stop()
    return {"trace": trace}
