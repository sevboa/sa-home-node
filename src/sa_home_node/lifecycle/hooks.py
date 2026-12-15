from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence

log = logging.getLogger(__name__)

HOOK_TIMEOUT_S = 30.0

CommandRunner = Callable[[list[str]], Awaitable[tuple[int, str, str]]]


async def run_hooks(
    commands: Sequence[str], arguments: Sequence[str] = (), *, run: CommandRunner, timeout_s: float = HOOK_TIMEOUT_S
) -> None:
    for command in commands:
        argv = ["sh", "-c", command, "sh", *arguments]
        try:
            code, _, stderr = await asyncio.wait_for(run(argv), timeout_s)
        except TimeoutError:
            log.error("Хук %r не уложился в %.0f с", command, timeout_s)
            continue
        except OSError as exc:
            log.error("Хук %r не запустился: %s", command, exc)
            continue
        if code != 0:
            log.error("Хук %r завершился с кодом %s: %s", command, code, stderr.strip())
