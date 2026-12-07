from __future__ import annotations

import argparse
import hashlib
import json
import logging
import subprocess
import sys
import tomllib
from pathlib import Path

from sa_home_node.config import DEFAULT_CONFIG

log = logging.getLogger(__name__)

WHEELS_NAME = "wheels.json"
WHEELS_DIR_NAME = "wheels"
GIT_TIMEOUT_S = 30.0
BUILD_TIMEOUT_S = 600.0


def add_build_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("build", help="собрать колесо плагина из клона на теге")
    parser.add_argument("clone", type=Path, help="путь к клону репозитория плагина")
    parser.add_argument("tag", help="тег (например v1.2.3)")
    parser.add_argument(
        "--out", type=Path, default=None, help="каталог колёс (по умолчанию рядом с конфигом ноды)"
    )


def build_wheels(clone: Path, tag: str, out: Path | None = None) -> int:
    out = Path(out) if out is not None else DEFAULT_CONFIG.expanduser().parent / WHEELS_DIR_NAME
    code = subprocess.run(
        ["git", "-C", str(clone), "checkout", "--detach", tag], check=False, timeout=GIT_TIMEOUT_S
    ).returncode
    if code != 0:
        log.error("git checkout %s в %s завершился кодом %s", tag, clone, code)
        return 2
    meta = tomllib.loads((clone / "pyproject.toml").read_text(encoding="utf-8"))
    name, version = meta["project"]["name"], meta["project"]["version"]
    records_path = out / WHEELS_NAME
    records = json.loads(records_path.read_text(encoding="utf-8")) if records_path.is_file() else []
    if any(r["package"] == name and r["version"] == version for r in records):
        return 0
    code = subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--no-isolate", "--output", "."],
        cwd=str(clone),
        check=False,
        timeout=BUILD_TIMEOUT_S,
    ).returncode
    if code != 0:
        log.error("сборка колеса %s в %s завершилась кодом %s", tag, clone, code)
        return 2
    built = sorted(clone.glob("*.whl"))
    if len(built) != 1:
        log.error("в %s после сборки %d файлов колеса, а не один", clone, len(built))
        return 2
    wheel = built[0]
    target = out / wheel.name
    wheel.replace(target)
    records.append(
        {
            "package": name,
            "version": version,
            "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
            "файл": wheel.name,
        }
    )
    records_path.write_text(json.dumps(records), encoding="utf-8")
    return 0


def run(args: argparse.Namespace) -> int:
    return build_wheels(args.clone, args.tag, args.out)


sys.modules.setdefault("sa_home_node.wheels", sys.modules[__name__])
