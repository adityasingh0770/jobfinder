"""Local background refresh, saved search inbox and calendar export."""
import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import timedelta
import json
import logging


from models import iso, now
from pipeline import run
from search import Search, search, CLOSED
from store import Conflict

LOG = logging.getLogger(__name__)


def _put(db, key, value):
    db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, json.dumps(value)))


def configure(store, boards, skills, minutes):
    with store.tx() as db:
        db.execute("BEGIN IMMEDIATE")
        current = {r["key"]: json.loads(r["value"]) for r in db.execute("SELECT * FROM settings")}
        period = current.get("interval", 0) if minutes is None else minutes
        if period and not boards:
            raise ValueError("Add a board or switch off automatic refresh.")
        if current.get("interval") != period or current.get("boards") != boards:
            _put(db, "next_sync", iso(now()+timedelta(minutes=period)) if period else None)
        _put(db, "interval", period)
        _put(db, "boards", boards)
        _put(db, "skills", skills)


def claim_due(store, at):
    # Claim under the SQLite writer lock to coordinate multiple server processes.
    with store.tx() as db:
        db.execute("BEGIN IMMEDIATE")
        cfg = {r["key"]: json.loads(r["value"]) for r in db.execute("SELECT * FROM settings")}
        if not cfg.get("interval") or not cfg.get("next_sync") or cfg["next_sync"] > iso(at):
            return []
        if db.execute("SELECT 1 FROM lease WHERE expires>?", (iso(at),)).fetchone():
            return []
        _put(db, "next_sync", iso(at+timedelta(minutes=cfg["interval"])))
        return cfg["boards"]


async def tick(store, client=None, at=None):
    at = at or now()
    boards = await asyncio.to_thread(claim_due, store, at)
    if not boards:
        return []
    try:
        results = await run(store, boards, client)
        outcome = f'{sum(r["state"]=="ok" for r in results)}/{len(results)} boards complete'
    except Conflict:
        outcome = "Skipped due to a concurrent sync"
        results = []
    except Exception:
        store.save("last_auto", {"at": iso(at), "summary": "Refresh failed. Check server logs."})
        raise
    store.save("last_auto", {"at": iso(at), "summary": outcome})
    return results


def lifespan_for(store, client):
    async def worker():
        while True:
            try:
                await tick(store, client)
            except Exception:
                LOG.exception("Refresh failed")
            await asyncio.sleep(30)

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(worker())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
    return lifespan


def high_water(store):
    with store.tx() as db:
        return db.execute("SELECT COALESCE(MAX(id),0) FROM jobs").fetchone()[0]


def save_watch(store, name, filters=None):
    with store.tx() as db:
        db.execute("BEGIN IMMEDIATE")
        cfg = {r["key"]: json.loads(r["value"]) for r in db.execute("SELECT * FROM settings")}
        watches, read = cfg.get("searches", {}), cfg.get("read", {})
        if filters is None:
            watches.pop(name, None)
            read.pop(name, None)
        else:
            if not name or (name not in watches and len(watches) >= 30):
                raise ValueError("Enter a name. Maximum 30 saved searches.")
            if watches.get(name) != filters:
                read[name] = db.execute("SELECT COALESCE(MAX(id),0) FROM jobs").fetchone()[0]
            watches[name] = filters
        _put(db, "searches", watches)
        _put(db, "read", read)
        return watches


def acknowledge(store, name, through):
    with store.tx() as db:
        db.execute("BEGIN IMMEDIATE")
        cfg = {r["key"]: json.loads(r["value"]) for r in db.execute("SELECT * FROM settings")}
        if name not in cfg.get("searches", {}):
            raise ValueError("Search no longer exists")
        maximum = db.execute("SELECT COALESCE(MAX(id),0) FROM jobs").fetchone()[0]
        if through > maximum:
            raise ValueError("Invalid inbox position")
        read = cfg.get("read", {})
        read[name] = max(read.get(name, 0), through)
        _put(db, "read", read)


def inbox(store, mode, name=None, offset=0):
    cfg = store.settings()
    through = high_water(store)
    groups = []
    for label, filters in cfg.get("searches", {}).items():
        if filters.get("mode", "live") != mode or (name is not None and name != label):
            continue
        cursor = cfg.get("read", {}).get(label, 0)
        matches = search(store, Search(**filters), after=cursor, through=through)
        groups.append({"name": label, "count": len(matches),
                       "jobs": matches[offset:offset+10] if name else matches[:3]})
    due = search(store, Search(mode=mode, archived=True, due=True, sort="followup"))
    return {"groups": groups, "through": through, "due": due[:10], "due_count": len(due)}


def _escape(value):
    return (value.replace("\\", "\\\\").replace("\r", "").replace("\n", "\\n")
            .replace(",", "\\,").replace(";", "\\;"))


def _fold(line):
    # RFC 5545 limits physical lines to 75 octets, including continuation spaces.
    chunk = ""
    for char in line:
        if len((chunk+char).encode()) > 75:
            yield chunk
            chunk = " "
        chunk += char
    yield chunk


def calendar(store, mode):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Job Finder//Follow-ups//EN",
             "CALSCALE:GREGORIAN"]
    stamp = now().strftime("%Y%m%dT%H%M%SZ")
    for row in store.rows(mode == "demo"):
        if not row["follow_up"] or row["status"] in CLOSED:
            continue
        lines.extend(["BEGIN:VEVENT", f'UID:job-{row["id"]}-{mode}@jobfinder.local',
                      "DTSTAMP:"+stamp, "SEQUENCE:"+str(row["revision"]),
                      "DTSTART;VALUE=DATE:"+row["follow_up"].replace("-", ""),
                      "SUMMARY:"+_escape("Follow up with "+row["company"]+" - "+row["title"]),
                      "TRANSP:TRANSPARENT", "END:VEVENT"])
    lines.append("END:VCALENDAR")
    return "\r\n".join(piece for line in lines for piece in _fold(line))+"\r\n"
