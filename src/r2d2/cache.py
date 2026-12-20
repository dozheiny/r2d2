"""SQLite cache of what was sent for a post, by Telegram file_id, so repeats resend instantly."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from r2d2.sender import OutMedia, SendOp

_SCHEMA = "CREATE TABLE IF NOT EXISTS sent (key TEXT PRIMARY KEY, ops_json TEXT NOT NULL, created_at INTEGER NOT NULL)"


def ops_to_json(ops: list[SendOp]) -> str:
    for op in ops:
        for m in op.media:
            if not isinstance(m.file, str) or m.thumbnail is not None:
                raise ValueError("only ops with Telegram file_ids can be cached")
    return json.dumps([asdict(op) for op in ops])


def ops_from_json(raw: str) -> list[SendOp]:
    return [
        SendOp(
            method=op["method"],
            media=[OutMedia(**m) for m in op["media"]],
            caption=op["caption"],
            text=op["text"],
        )
        for op in json.loads(raw)
    ]


class FileCache:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(_SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:  # commits on success, rolls back on error
                yield db
        finally:
            db.close()

    def _get(self, key: str) -> list[SendOp] | None:
        with self._connect() as db:
            row = db.execute("SELECT ops_json FROM sent WHERE key = ?", (key,)).fetchone()
        return ops_from_json(row[0]) if row else None

    def _put(self, key: str, raw: str) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO sent (key, ops_json, created_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET ops_json = excluded.ops_json, created_at = excluded.created_at",
                (key, raw, int(time.time())),
            )

    def _delete(self, key: str) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM sent WHERE key = ?", (key,))

    async def get(self, key: str) -> list[SendOp] | None:
        return await asyncio.to_thread(self._get, key)

    async def put(self, key: str, ops: list[SendOp]) -> None:
        await asyncio.to_thread(self._put, key, ops_to_json(ops))

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._delete, key)
