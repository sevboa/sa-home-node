from __future__ import annotations

import asyncio
from typing import Any


class ReadyMixin:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.ready = asyncio.Event()

    async def wait_ready(self) -> None:
        await self.ready.wait()

    async def run_command(self, action: str, args: dict[str, Any]) -> dict[str, Any]:
        await self.wait_ready()
        return await super().run_command(action, args)
