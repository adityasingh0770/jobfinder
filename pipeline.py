"""One sync path for the dashboard and optional local scheduler."""
import asyncio
import sqlite3
import uuid
from sources import collect, validate_board
from store import Conflict


async def run(store, boards, client=None):
    if not 1 <= len(boards) <= 20:
        raise ValueError("Choose 1 to 20 boards")
    for spec in boards:
        validate_board(spec)
    with store.lock(str(uuid.uuid4())):
        reports = []
        for batch in await collect(boards, client):
            complete = not (batch["skipped"] or batch["warning"] or batch["error"])
            args = dict(spec=batch["board"], jobs=batch["jobs"], skipped=batch["skipped"],
                        requests=batch["requests"], warning=batch["warning"],
                        error=batch["error"], complete=complete)
            try:
                report = await asyncio.to_thread(store.sync, **args)
            except (Conflict, sqlite3.IntegrityError, ValueError) as exc:
                report = store.sync([], batch["board"], error=str(exc), requests=batch["requests"])
            reports.append(report)
        return reports
