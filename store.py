"""Versioned SQLite storage. Each board snapshot commits as a single transaction."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
from datetime import timedelta
from models import iso, now, Job

STATUSES = ("Not applied", "Saved", "Applied", "Interview", "Rejected", "Offer", "Withdrawn")
COLUMNS = tuple(Job.__dataclass_fields__)
SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(
 id INTEGER PRIMARY KEY, source TEXT, board TEXT, external_id TEXT,
 company TEXT, title TEXT, location TEXT, description TEXT, employment TEXT,
 apply_url TEXT NOT NULL, date_at TEXT, date_kind TEXT,
 category TEXT, eligibility TEXT, eligibility_reason TEXT, email TEXT, email_evidence TEXT,
 sample INTEGER NOT NULL DEFAULT 0, first_seen TEXT, last_seen TEXT, active INTEGER NOT NULL DEFAULT 1,
 status TEXT NOT NULL DEFAULT 'Not applied', notes TEXT DEFAULT '', UNIQUE(sample,apply_url)
);
CREATE INDEX IF NOT EXISTS jobs_filter ON jobs(sample,active,eligibility,category);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(sample,status);
CREATE TABLE IF NOT EXISTS listings(
 provider TEXT, board TEXT, external_id TEXT, job_id INTEGER NOT NULL REFERENCES jobs(id),
 snapshot TEXT NOT NULL, seen TEXT NOT NULL, misses INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(provider,board,external_id)
);
CREATE INDEX IF NOT EXISTS by_job ON listings(job_id,misses);
CREATE TABLE IF NOT EXISTS history(
 id INTEGER PRIMARY KEY, job_id INTEGER REFERENCES jobs(id), at TEXT, event TEXT, detail TEXT
);
CREATE INDEX IF NOT EXISTS by_history ON history(job_id,id);
CREATE TABLE IF NOT EXISTS runs(
 id INTEGER PRIMARY KEY, at TEXT, board TEXT, state TEXT, received INTEGER, skipped INTEGER,
 requests INTEGER, added INTEGER, changed INTEGER, archived INTEGER, restored INTEGER, detail TEXT
);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS lease(id INTEGER PRIMARY KEY, owner TEXT, expires TEXT);
"""


class Conflict(Exception):
    """Caller attempted to update a stale application or ambiguous identity."""


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.tx() as db:
            db.execute("PRAGMA journal_mode=WAL")
            if db.execute("PRAGMA user_version").fetchone()[0] > 2:
                raise ValueError("Database requires a newer version of Job Finder")
            db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            cols = {r["name"] for r in db.execute("PRAGMA table_info(jobs)")}
            for col, kind in {"original_url": "TEXT DEFAULT ''", "workplace": "TEXT DEFAULT 'Unknown'",
                              "revision": "INTEGER DEFAULT 0", "follow_up": "TEXT DEFAULT ''"}.items():
                if col not in cols:
                    db.execute(f"ALTER TABLE jobs ADD COLUMN {col} {kind}")
            if db.execute("PRAGMA user_version").fetchone()[0] < 2:
                db.execute("UPDATE jobs SET original_url=apply_url WHERE original_url=''")
                # Preserve legacy notes and IDs. Refuse ambiguous legacy identities.
                for row in db.execute("SELECT * FROM jobs"):
                    snap = json.dumps({k: row[k] for k in COLUMNS}, sort_keys=True)
                    db.execute("INSERT INTO listings VALUES(?,?,?,?,?,?,?)",
                               (row["source"], row["board"], row["external_id"], row["id"],
                                snap, row["last_seen"], 0 if row["active"] else 2))
                db.execute("PRAGMA user_version=2")

    @contextmanager
    def tx(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _event(db, jid, event, detail):
        db.execute("INSERT INTO history(job_id,at,event,detail) VALUES(?,?,?,?)", (jid, iso(now()), event, detail))

    def _apply(self, db, jobs, spec, complete, result):
        provider, board = spec.split(":", 1)
        stamp = iso(now())
        affected = set()
        seen = set()
        fields = ",".join(COLUMNS)
        placeholders = ",".join("?" for _ in COLUMNS)
        for job in jobs:
            if (job.source, job.board) != (provider, board) or job.sample != (provider == "demo"):
                raise ValueError("Snapshot provenance mismatch")
            if job.external_id in seen:
                raise Conflict("Repeated source ID in one snapshot")
            seen.add(job.external_id)
            value = job.as_dict()
            snapshot = json.dumps(value, sort_keys=True)
            ref = db.execute("SELECT job_id FROM listings WHERE provider=? AND board=? AND external_id=?",
                             (provider, board, job.external_id)).fetchone()
            by_url = db.execute("SELECT id FROM jobs WHERE sample=? AND apply_url=?",
                                (job.sample, job.apply_url)).fetchone()
            if ref and by_url and ref[0] != by_url[0]:
                raise Conflict("URL now belongs to a different tracked job. Board left unchanged.")
            if ref or by_url:
                jid = (ref or by_url)[0]
            else:
                jid = db.execute(f"INSERT INTO jobs({fields},first_seen,last_seen) VALUES({placeholders},?,?)",
                                 (*[value[k] for k in COLUMNS], stamp, stamp)).lastrowid
                result["added"] += 1
                self._event(db, jid, "Discovered", spec)
            db.execute("""INSERT INTO listings VALUES(?,?,?,?,?,?,0)
                ON CONFLICT(provider,board,external_id) DO UPDATE SET
                snapshot=excluded.snapshot,seen=excluded.seen,misses=0""",
                       (provider, board, job.external_id, jid, snapshot, stamp))
            affected.add(jid)
        if complete:
            missing = db.execute("""SELECT external_id,job_id FROM listings
                WHERE provider=? AND board=? AND misses<2""", (provider, board)).fetchall()
            for item in missing:
                if item["external_id"] not in seen:
                    db.execute("""UPDATE listings SET misses=misses+1
                        WHERE provider=? AND board=? AND external_id=?""", (provider, board, item["external_id"]))
                    affected.add(item["job_id"])
        # Keep a job open while any mirror still reports it. Prefer a currently observed source.
        for jid in sorted(affected):
            best = db.execute("""SELECT snapshot,seen FROM listings WHERE job_id=? AND misses<2
                ORDER BY misses, seen DESC, provider, board, external_id LIMIT 1""", (jid,)).fetchone()
            old = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
            if not best:
                if old["active"]:
                    db.execute("UPDATE jobs SET active=0 WHERE id=?", (jid,))
                    result["archived"] += 1
                    self._event(db, jid, "Archived", "Absent for two complete snapshots")
                continue
            record = json.loads(best["snapshot"])
            changed = [k for k in ("title", "location", "description", "employment", "apply_url", "workplace",
                                    "date_at", "date_kind") if old[k] != record[k]]
            if changed:
                result["changed"] += 1
                self._event(db, jid, "Listing changed", ", ".join(changed))
            if not old["active"]:
                result["restored"] += 1
                self._event(db, jid, "Reopened", spec)
            assignments = ",".join(f"{k}=?" for k in COLUMNS)
            db.execute(f"UPDATE jobs SET {assignments},last_seen=?,active=1 WHERE id=?",
                       (*[record[k] for k in COLUMNS], best["seen"], jid))

    def sync(self, jobs, spec, complete=True, skipped=0, requests=0, error="", warning=""):
        result = dict(board=spec, state="failed" if error else "ok" if complete else "partial",
                      received=len(jobs), skipped=skipped, requests=requests, added=0, changed=0,
                      archived=0, restored=0, detail=error or warning)
        with self.tx() as db:
            db.execute("BEGIN IMMEDIATE")
            if not error:
                self._apply(db, jobs, spec, complete, result)
            db.execute("""INSERT INTO runs(at,board,state,received,skipped,requests,added,changed,archived,restored,detail)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (iso(now()), *result.values()))
        return result

    def rows(self, sample=None, archived=True, filters=None, after=0, through=None):
        clauses, params = ["id>?"], [after]
        if through is not None:
            clauses.append("id<=?")
            params.append(through)
        if sample is not None:
            clauses.append("sample=?")
            params.append(sample)
        if not archived:
            clauses.append("active=1")
        for field, value in (filters or {}).items():
            if field not in {"eligibility", "category", "status", "workplace", "source"}:
                raise ValueError("Unknown filter")
            if value:
                clauses.append(field+"=?")
                params.append(value)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self.tx() as db:
            return [dict(r) for r in db.execute("SELECT * FROM jobs"+where, params)]

    def detail(self, jid):
        with self.tx() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
            if not row:
                return None
            events = db.execute("SELECT at,event,detail FROM history WHERE job_id=? ORDER BY id DESC LIMIT 100", (jid,))
            return dict(row) | {"history": [dict(v) for v in events]}

    def update(self, job_id, status, notes, revision=None, follow_up=None):
        if status not in STATUSES:
            raise ValueError("Unknown status")
        with self.tx() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                return False
            if revision is not None and row["revision"] != revision:
                raise Conflict("This application changed in another tab. Reopen it before saving.")
            follow_up = row["follow_up"] if follow_up is None else follow_up
            if (status, notes, follow_up) == (row["status"], row["notes"], row["follow_up"]):
                return True
            db.execute("UPDATE jobs SET status=?,notes=?,follow_up=?,revision=revision+1 WHERE id=?",
                       (status, notes, follow_up, job_id))
            if status != row["status"]:
                self._event(db, job_id, "Status", row["status"]+" → "+status)
            if follow_up != row["follow_up"]:
                self._event(db, job_id, "Follow-up", follow_up or "Cleared")
            if notes != row["notes"]:
                self._event(db, job_id, "Notes", "Updated" if notes else "Cleared")
        return True

    def runs(self):
        with self.tx() as db:
            return [dict(r) for r in db.execute("SELECT * FROM runs WHERE board!='demo:examples' ORDER BY id DESC LIMIT 50")]

    def settings(self):
        with self.tx() as db:
            return {r["key"]: json.loads(r["value"]) for r in db.execute("SELECT * FROM settings")}

    def save(self, key, value):
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, json.dumps(value)))

    @contextmanager
    def lock(self, owner):
        with self.tx() as db:
            db.execute("DELETE FROM lease WHERE expires<=?", (iso(now()),))
            if not db.execute("INSERT OR IGNORE INTO lease VALUES(1,?,?)",
                              (owner, iso(now()+timedelta(minutes=15)))).rowcount:
                raise Conflict("A sync is already in progress")
        try:
            yield
        finally:
            with self.tx() as db:
                db.execute("DELETE FROM lease WHERE owner=?", (owner,))
