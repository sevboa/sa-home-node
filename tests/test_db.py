from __future__ import annotations

import asyncio
import sqlite3

import pytest

from sa_home_node.db import Database, add_column_if_missing


async def test_add_column_if_missing(tmp_path) -> None:
    db = Database(tmp_path / "a.sqlite")
    await db.open()
    try:
        await db.conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
        assert await add_column_if_missing(db, "t", "note", "TEXT NOT NULL DEFAULT 'x'") is True
        assert await add_column_if_missing(db, "t", "note", "TEXT") is False
        await db.conn.execute("INSERT INTO t (id) VALUES (1)")
        assert await db.fetch_all("SELECT id, note FROM t") == [{"id": 1, "note": "x"}]
    finally:
        await db.close()


async def test_transaction_rolls_back_on_cancelled_error(tmp_path) -> None:
    db = Database(tmp_path / "cancel.sqlite")
    await db.open()
    entered = asyncio.Event()
    try:
        await db.conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
        await db.conn.commit()

        async def worker() -> None:
            async with db.transaction() as conn:
                await conn.execute("INSERT INTO t (id) VALUES (1)")
                entered.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(worker())
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await db.fetch_all("SELECT id FROM t") == []
        assert db.conn.in_transaction is False
        async with db.transaction() as conn:
            await conn.execute("INSERT INTO t (id) VALUES (2)")
        assert await db.fetch_all("SELECT id FROM t") == [{"id": 2}]
    finally:
        await db.close()


async def test_open_default_preserves_synchronous(tmp_path) -> None:
    plain_path = tmp_path / "plain.sqlite"
    plain = sqlite3.connect(plain_path)
    plain.execute("PRAGMA journal_mode=WAL")
    expected = plain.execute("PRAGMA synchronous").fetchone()[0]
    plain.close()

    db = Database(tmp_path / "default.sqlite")
    await db.open()
    try:
        async with db.conn.execute("PRAGMA synchronous") as cur:
            row = await cur.fetchone()
        assert row is not None
        assert row[0] == expected
    finally:
        await db.close()


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("OFF", 0),
        ("NORMAL", 1),
        ("FULL", 2),
        ("EXTRA", 3),
        ("full", 2),
    ],
)
async def test_open_synchronous_modes(tmp_path, mode: str, expected: int) -> None:
    db = Database(tmp_path / f"{mode}.sqlite")
    await db.open(synchronous=mode)
    try:
        async with db.conn.execute("PRAGMA synchronous") as cur:
            row = await cur.fetchone()
        assert row is not None
        assert row[0] == expected
    finally:
        await db.close()


@pytest.mark.parametrize("mode", ["", "INVALID", "FULL; DROP TABLE t"])
async def test_open_synchronous_rejects_invalid(tmp_path, mode: str) -> None:
    path = tmp_path / "missing" / "bad.sqlite"
    db = Database(path)
    with pytest.raises(ValueError):
        await db.open(synchronous=mode)
    assert not path.exists()
    with pytest.raises(RuntimeError):
        _ = db.conn


async def test_open_quick_check_passes_on_healthy_db(tmp_path) -> None:
    path = tmp_path / "healthy.sqlite"
    db = Database(path)
    await db.open(synchronous="FULL", quick_check=True)
    try:
        await db.conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, value TEXT)")
        await db.conn.execute("INSERT INTO t (id, value) VALUES (1, 'ok')")
        await db.conn.commit()
    finally:
        await db.close()

    reopened = Database(path)
    await reopened.open(synchronous="FULL", quick_check=True)
    try:
        assert await reopened.fetch_all("SELECT id, value FROM t") == [{"id": 1, "value": "ok"}]
    finally:
        await reopened.close()


async def test_open_quick_check_fails_on_garbage_file(tmp_path) -> None:
    path = tmp_path / "garbage.sqlite"
    path.write_bytes(b"not a sqlite database" * 200)
    db = Database(path)
    with pytest.raises(RuntimeError, match="quick_check"):
        await db.open(quick_check=True)
    with pytest.raises(RuntimeError):
        _ = db.conn


async def test_open_quick_check_fails_on_corrupted_btree_page(tmp_path) -> None:
    path = tmp_path / "corrupt.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, payload TEXT)")
    conn.executemany("INSERT INTO t (id, payload) VALUES (?, ?)", [(i, "x" * 200) for i in range(200)])
    conn.commit()
    conn.close()

    data = bytearray(path.read_bytes())
    assert len(data) > 4128
    for idx in range(4096, 4128):
        data[idx] ^= 0xFF
    path.write_bytes(data)

    db = Database(path)
    with pytest.raises(RuntimeError, match="quick_check"):
        await db.open(quick_check=True)
    with pytest.raises(RuntimeError):
        _ = db.conn
