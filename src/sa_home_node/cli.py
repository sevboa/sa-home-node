import argparse
import asyncio
import logging
import subprocess
import sys
import tomllib
from pathlib import Path

from sa_home_node.backup.cli import add_backup_parser
from sa_home_node.backup.cli import run as run_backup
from sa_home_node.config import ConfigError
from sa_home_node.content import ContentError
from sa_home_node.ctl import run as ctl_run
from sa_home_node.ctl.cli import build_parser as build_ctl_parser
from sa_home_node.fixups.runner import fix_command
from sa_home_node.host import current
from sa_home_node.lifecycle.build import add_build_parser
from sa_home_node.lifecycle.build import run as run_build
from sa_home_node.migrate import check, unit
from sa_home_node.migrate_data import SnapshotError, collect_snapshot, verify_manifest
from sa_home_node.migrate_stand import StandError, deploy_stand
from sa_home_node.node import run_node, run_service
from sa_home_node.plugins import PluginError, available, load_plugins
from sa_home_node.wizard.run import add_init_parser, run_init


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "ctl":
        ctl_args = build_ctl_parser("sa-home-node ctl").parse_args(argv[1:])
        return asyncio.run(ctl_run.run(ctl_args))

    parser = argparse.ArgumentParser(prog="sa-home-node", description="Управление нодой sa-home-node")
    subparsers = parser.add_subparsers(dest="command")
    run_parser = subparsers.add_parser("run", help="запуск ноды")
    run_parser.add_argument("--config", type=Path, default=None, help="путь к config.toml")
    service_parser = subparsers.add_parser("service", help="запуск процессной службы")
    service_parser.add_argument("name", help="имя службы")
    service_parser.add_argument("--instance", default="", help="имя экземпляра")
    service_parser.add_argument("--config", type=Path, default=None, help="путь к config.toml")
    service_parser.add_argument("--plugin", default=None, help="имя плагина-владельца службы")
    fix_parser = subparsers.add_parser("fix", help="применить фиксапы")
    fix_parser.add_argument("--config", type=Path, default=None, help="путь к config.toml")
    fix_parser.add_argument("--list", dest="list_only", action="store_true", help="показать список фиксапов")
    fix_parser.add_argument("--dry-run", action="store_true", help="только проверить, ничего не применять")
    fix_parser.add_argument("--only", default="", help="id фиксапов через запятую")
    plugins_parser = subparsers.add_parser("plugins", help="список установленных плагинов")
    plugins_subparsers = plugins_parser.add_subparsers(dest="plugins_command")
    add_build_parser(plugins_subparsers)
    add_backup_parser(subparsers)
    subparsers.add_parser("ctl", help="консоль управления нодой")
    add_init_parser(subparsers)
    migrate_parser = subparsers.add_parser("migrate", help="помощь при переезде с прототипа")
    migrate_subparsers = migrate_parser.add_subparsers(dest="migrate_command")
    migrate_check_parser = migrate_subparsers.add_parser("check", help="отчёт о потерях конфига прототипа")
    migrate_check_parser.add_argument("--config", type=Path, required=True, help="путь к config.toml")
    migrate_unit_parser = migrate_subparsers.add_parser("unit", help="юнит systemd пользователя для ноды")
    migrate_unit_parser.add_argument("--config", type=Path, required=True, help="путь к config.toml")
    migrate_unit_parser.add_argument(
        "--write", action="store_true", help="записать юнит в ~/.config/systemd/user"
    )
    migrate_snapshot_parser = migrate_subparsers.add_parser(
        "snapshot", help="онлайн-копия данных ноды для переезда"
    )
    migrate_snapshot_parser.add_argument("--config", type=Path, required=True, help="путь к config.toml")
    migrate_snapshot_parser.add_argument("--out", type=Path, required=True, help="каталог снапшота")
    migrate_snapshot_parser.add_argument("--work-dir", type=Path, default=None, help="рабочий каталог ноды (по умолчанию — каталог конфига)")
    migrate_verify_parser = migrate_subparsers.add_parser(
        "verify", help="сверка живых данных с манифестом снапшота"
    )
    migrate_verify_parser.add_argument("--manifest", type=Path, required=True, help="путь к manifest.json")
    migrate_verify_parser.add_argument("--config", type=Path, required=True, help="путь к config.toml")
    migrate_verify_parser.add_argument("--work-dir", type=Path, default=None, help="рабочий каталог ноды (по умолчанию — каталог конфига)")
    migrate_stand_parser = migrate_subparsers.add_parser("stand", help="развернуть снимок в каталог стенда")
    migrate_stand_parser.add_argument(
        "--config", type=Path, required=True, help="путь к config.toml снапшота"
    )
    migrate_stand_parser.add_argument("--dir", type=Path, required=True, help="рабочий каталог стенда")
    migrate_stand_parser.add_argument("--force", action="store_true", help="переписать существующий каталог")
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 2
    if args.command == "migrate":
        if args.migrate_command == "unit":
            return run_migrate_unit(args)
        if args.migrate_command == "snapshot":
            return run_migrate_snapshot(args)
        if args.migrate_command == "verify":
            return run_migrate_verify(args)
        if args.migrate_command == "stand":
            return run_migrate_stand(args)
        return run_migrate_check(args)
    if args.command == "plugins":
        if args.plugins_command == "build":
            return run_build(args)
        names = sorted(available())
        if not names:
            print("плагины не установлены")
        else:
            for name in names:
                print(name)
        return 0
    if args.command == "backup":
        return run_backup(args)
    if args.command == "fix":
        only = tuple(fid for fid in args.only.split(",") if fid)
        return fix_command(args.config, dry_run=args.dry_run, only=only, list_only=args.list_only)
    if args.command == "init":
        interactive = sys.stdin.isatty() and not args.non_interactive
        host = current()
        executable = str(Path(sys.argv[0]).resolve())

        def run_step(cmd_argv: list[str]) -> bool:
            result = subprocess.run(cmd_argv, check=False)
            return result.returncode == 0

        def fix(path: Path) -> int:
            return fix_command(path, dry_run=False, only=(), list_only=False)

        return run_init(
            args,
            reply=input,
            interactive=interactive,
            host=host,
            run_step=run_step,
            fix=fix,
            executable=executable,
        )
    logging.basicConfig(level=logging.INFO)
    try:
        if args.command == "run":
            if asyncio.run(run_node(args.config)):
                return current().self_restart(sys.argv)
        else:
            return asyncio.run(run_service(args.name, args.instance, args.config, plugin=args.plugin))
    except (ConfigError, ContentError, PluginError) as e:
        print(f"ошибка: {e}", file=sys.stderr)
        return 2
    return 0


def run_migrate_unit(args: argparse.Namespace) -> int:
    executable = str(Path(sys.argv[0]).resolve())
    print(unit(args.config, args.write, executable))
    return 0


def run_migrate_verify(args: argparse.Namespace) -> int:
    try:
        diffs = verify_manifest(args.manifest, args.config, work_dir=args.work_dir)
    except SnapshotError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 2
    if not diffs:
        print("расхождений нет")
        return 0
    for item in diffs:
        print(item)
    return 1


def run_migrate_check(args: argparse.Namespace) -> int:
    path: Path = args.config
    if not path.is_file():
        print(f"Файл конфига не найден: {path}", file=sys.stderr)
        return 2
    with path.open("rb") as f:
        raw = tomllib.load(f)
    plugins = [*load_plugins([]), *(ep.load() for ep in available().values())]
    report = check(raw, plugins)
    print("Назначения служб ([node].assignments):")
    for name, spec in report.assignments:
        print(f"  {name}: {spec or 'нет плагина'}")
    print("Секции конфига:")
    for name, owner in report.sections:
        print(f"  [{name}]: {owner or 'нет плагина'}")
    if report.unknown_keys:
        print("Неизвестные ключи:")
        for key in report.unknown_keys:
            print(f"  {key}")
    if report.add_to_node:
        print("Добавить в [node]: " + ", ".join(report.add_to_node))
    return 0 if report.clean else 1


def run_migrate_snapshot(args: argparse.Namespace) -> int:
    try:
        manifest = collect_snapshot(args.config, args.out, work_dir=args.work_dir)
    except SnapshotError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1
    for name, entry in manifest["databases"].items():
        rows = sum(entry["tables"].values())
        print(
            f"{name}: integrity_check={entry['integrity_check']}, "
            f"таблиц {len(entry['tables'])}, строк {rows}, sha256 {entry['sha256'][:16]}…"
        )
    for item in manifest["excluded"]:
        print(f"не скопировано: {item['path']} ({item['size']} байт)")
    print(f"manifest: {args.out / 'manifest.json'}")
    return 0


def run_migrate_stand(args: argparse.Namespace) -> int:
    executable = str(Path(sys.argv[0]).resolve())
    config_path: Path = args.config
    if not config_path.is_file():
        print(f"Файл конфига не найден: {config_path}", file=sys.stderr)
        return 2
    plugins = [*load_plugins([]), *(ep.load() for ep in available().values())]
    try:
        deploy_stand(config_path, args.dir, plugins, executable, force=args.force)
    except StandError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1
    return 0
