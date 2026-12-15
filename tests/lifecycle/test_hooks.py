from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import pytest

from sa_home_node.lifecycle.hooks import run_hooks
from sa_home_node.lifecycle.power import run_command


@pytest.mark.parametrize(
    ("outcome", "logged"),
    [
        ((1, "", "boom"), "завершился с кодом 1: boom"),
        (FileNotFoundError("sh"), "не запустился"),
        ("hang", "не уложился"),
    ],
)
async def test_failed_hook_is_logged_and_next_hook_still_runs(
    outcome: object, logged: str, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[list[str]] = []

    async def run(argv: list[str]) -> tuple[int, str, str]:
        calls.append(argv)
        if argv[2] == "second":
            return 0, "", ""
        if outcome == "hang":
            await asyncio.sleep(10)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    with caplog.at_level(logging.ERROR):
        await run_hooks(["first", "second"], ["poweroff"], run=run, timeout_s=0.01)
    assert [argv[2] for argv in calls] == ["first", "second"]
    assert calls[0] == ["sh", "-c", "first", "sh", "poweroff"]
    assert logged in caplog.text


async def test_hook_runs_through_real_shell_with_arguments(tmp_path: Path) -> None:
    marker = tmp_path / "marker"
    await run_hooks([f'echo "$1" > {marker}'], ["suspend"], run=run_command)
    assert marker.read_text() == "suspend\n"
