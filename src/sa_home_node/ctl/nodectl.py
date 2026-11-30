from __future__ import annotations

import asyncio

from sa_home_node.ctl import run as ctl_run
from sa_home_node.ctl.cli import build_parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser("nodectl").parse_args(argv)
    return asyncio.run(ctl_run.run(args))
