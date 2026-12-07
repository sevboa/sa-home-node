from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import tomllib
from pathlib import Path

MEDIA_DIRS = frozenset({"media", "away-media"})
BAK_MARK = ".bak-"


class SnapshotError(Exception):
    pass


def _resolve(base: Path, raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else base / path


def _scan_dir(root: Path) -> tuple[list[Path], list[Path]]:
    baks: list[Path] = []
    media: list[Path] = []
    for item in root.iterdir():
        if item.is_dir() and item.name in MEDIA_DIRS:
            media.append(item)
        elif item.is_file() and BAK_MARK in item.name:
            baks.append(item)
        elif item.is_dir():
            sub_baks, sub_media = _scan_dir(item)
            baks.extend(sub_baks)
            media.extend(sub_media)
    return baks, media


def _dir_size(root: Path) -> int:
    return sum(item.stat().st_size for item in root.rglob("*") if item.is_file())


def _copy_database(src: Path, dst: Path) -> dict:
    src_conn = sqlite3.connect(src)
    dst_conn = sqlite3.connect(dst)
    try:
        src_conn.backup(dst_conn)
        check = dst_conn.execute("PRAGMA integrity_check").fetchone()[0]
        entries = _schema(dst_conn)
        tables = {
            name: dst_conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            for name, _ in entries
        }
        dst_conn.close()
    finally:
        src_conn.close()
    return {
        "integrity_check": check,
        "tables": dict(tables),
        "schema": [{"name": name, "sql": sql} for name, sql in entries],
        "sha256": hashlib.sha256(dst.read_bytes()).hexdigest(),
    }


def _columns(sql: str) -> set[str]:
    if "(" not in sql:
        return set()
    body = sql[sql.index("(") + 1 :]
    body = body[: body.find(")")]
    skip = {"check", "constraint", "unique", "foreign"}
    cols: set[str] = set()
    for item in body.split(","):
        word = item.split()[0].lower()
        if word not in skip:
            cols.add(word)
    return cols


def _schema(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    return [
        (name, sql)
        for name, sql in conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table'"
        )
        if not name.startswith("sqlite_")
    ]


def verify_manifest(manifest_path: Path, config_path: Path, work_dir: Path | None = None) -> list[str]:
    manifest_path = Path(manifest_path)
    if not manifest_path.is_file():
        raise SnapshotError(f"Файл манифеста не найден: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    config_path = Path(config_path)
    if not config_path.is_file():
        raise SnapshotError(f"Файл конфига не найден: {config_path}")
    with config_path.open("rb") as f:
        raw = tomllib.load(f)
    node = raw["node"]
    base = work_dir if work_dir is not None else config_path.parent
    data_dir = _resolve(base, node.get("data_dir", "data"))
    if not data_dir.is_dir():
        raise SnapshotError(f"Каталог данных не найден: {data_dir}")
    known = manifest["databases"]
    live = {db.name for db in data_dir.glob("*.sqlite")}
    diffs: list[str] = []
    for name in sorted(live - set(known)):
        diffs.append(f"{name}: файл БД появился после снапшота")
    for name in sorted(set(known) - live):
        diffs.append(f"{name}: файл БД пропал")
    for db in sorted(data_dir.glob("*.sqlite"), key=lambda p: p.name):
        name = db.name
        entry = known.get(name)
        if entry is None:
            continue
        conn = sqlite3.connect(db)
        try:
            check = conn.execute("PRAGMA integrity_check").fetchone()[0]
        except sqlite3.DatabaseError:
            check = "malformed"
        if check != "ok":
            diffs.append(f"{name}: integrity_check={check}, не ok")
        try:
            current = _schema(conn)
            counts = {
                t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                for t, _ in current
            }
        except sqlite3.DatabaseError:
            conn.close()
            continue
        conn.close()
        old_schema = {e["name"]: e["sql"] for e in entry["schema"]}
        names = {t for t, _ in current}
        for t in sorted(set(old_schema) - names):
            diffs.append(f"{name}: таблица {t} пропала")
        for t in sorted(names - set(old_schema)):
            diffs.append(f"{name}: таблица {t} появилась")
        for t, sql in current:
            if t not in old_schema:
                continue
            old_sql = old_schema[t]
            if old_sql != sql:
                dropped = _columns(old_sql) - _columns(sql)
                added = _columns(sql) - _columns(old_sql)
                parts = []
                if dropped:
                    parts.append("убранные колонки: " + ", ".join(sorted(dropped)))
                if added:
                    parts.append("добавленные колонки: " + ", ".join(sorted(added)))
                tail = "; ".join(parts) if parts else "текст CREATE TABLE изменился"
                diffs.append(f"{name}: таблица {t}: {tail}")
        for t in sorted(set(counts) & set(entry["tables"])):
            old = entry["tables"][t]
            if counts[t] < old:
                diffs.append(
                    f"{name}: таблица {t}: строк убилось ({counts[t]} против {old})"
                )
    return diffs


def collect_snapshot(config_path: Path, out_dir: Path, work_dir: Path | None = None) -> dict:
    config_path = Path(config_path)
    if not config_path.is_file():
        raise SnapshotError(f"Файл конфига не найден: {config_path}")
    with config_path.open("rb") as f:
        raw = tomllib.load(f)
    node = raw["node"]
    base = work_dir if work_dir is not None else config_path.parent
    data_dir = _resolve(base, node.get("data_dir", "data"))
    if not data_dir.is_dir():
        raise SnapshotError(f"Каталог данных не найден: {data_dir}")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(config_path, out_dir / "config.toml")
    databases: dict[str, dict] = {}
    for db in sorted(data_dir.glob("*.sqlite"), key=lambda p: p.name):
        databases[db.name] = _copy_database(db, out_dir / db.name)
    for json_file in sorted(data_dir.rglob("*.json"), key=lambda p: p.name):
        rel = json_file.relative_to(data_dir)
        if any(part.name in MEDIA_DIRS for part in rel.parents):
            continue
        target = out_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(json_file, target)
    state_path = _resolve(base, node.get("state_path", "./data/node-state.json"))
    if state_path.is_file():
        shutil.copyfile(state_path, out_dir / state_path.name)
    instances = data_dir / "instances"
    if instances.is_dir():
        shutil.copytree(instances, out_dir / "instances", dirs_exist_ok=True)
    baks, media = _scan_dir(data_dir)
    excluded = [
        {"path": str(item.relative_to(data_dir)), "size": item.stat().st_size}
        for item in sorted(baks, key=lambda p: p.name)
    ] + [
        {"path": str(item.relative_to(data_dir)), "size": _dir_size(item)}
        for item in sorted(media, key=lambda p: p.name)
    ]
    manifest = {"databases": databases, "excluded": excluded}
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest
