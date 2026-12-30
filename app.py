"""Loopback-only personal job search API."""
import csv
from datetime import date
import os
from pathlib import Path
from typing import Annotated, Literal
from insights import summarize, extract
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import Response, FileResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from demo import examples
from exchange import export_csv, parse_csv
from pipeline import run
from models import build_job, normalize_link, explain
from workflow import configure, lifespan_for, inbox, acknowledge, save_watch, calendar
from search import Search, search
from sources import validate_board
from store import Store, Conflict

ROOT = Path(__file__).resolve().parent


class SyncRequest(BaseModel):
    boards: list[str] = Field(min_length=1, max_length=20)


class Update(BaseModel):
    status: str
    notes: str = Field(max_length=4000)
    revision: int = Field(ge=0)
    follow_up: str | None = Field(default=None, max_length=10)


class Capture(BaseModel):
    company: str = Field(min_length=1, max_length=250)
    title: str = Field(min_length=1, max_length=500)
    apply_url: str = Field(min_length=1, max_length=4096)
    location: str = Field(default="", max_length=500)
    description: str = Field(default="", max_length=35000)


class ReadPosition(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    through: int = Field(ge=0, le=9223372036854775807)


class Preferences(BaseModel):
    interval: Literal[0, 30, 60, 180, 360, 720, 1440] | None = None
    skills: str = Field(default="", max_length=250)
    boards: list[str] = Field(default_factory=list, max_length=20)


class Saved(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    filters: Search


class ImportRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2_000_000)
    commit: bool = False


def create_app(db_path=None, client=None):
    store = Store(db_path or os.getenv("JOBFINDER_DB", str(ROOT/"data/jobs.sqlite3")))
    app = FastAPI(title="Job Finder", version="3.0.0", lifespan=lifespan_for(store, client))
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    app.mount("/static", StaticFiles(directory=ROOT/"static"), name="static")

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if request.method not in ("GET", "HEAD"):
            origin = request.headers.get("origin")
            if origin and origin != str(request.base_url).rstrip("/"):
                return JSONResponse({"detail": "Cross-origin write refused"}, 403)
            if request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse({"detail": "Cross-site write refused"}, 403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path == "/":
            response.headers["Content-Security-Policy"] = "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
        return response

    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        return JSONResponse({"detail": str(exc)}, 409)

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({"detail": str(exc)}, 422)

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(ROOT/"static/index.html")

    @app.get("/api/health")
    def health():
        with store.tx() as db:
            db.execute("SELECT 1 FROM jobs LIMIT 1")
        return {"status": "ok"}

    @app.post("/api/demo")
    def seed_demo():
        with store.lock(str(uuid4())):
            if not store.rows(True):
                store.sync(examples(), "demo:examples")
        return {"ok": True}

    @app.post("/api/sync")
    async def sync(payload: SyncRequest):
        return {"boards": await run(store, payload.boards, client)}

    @app.get("/api/runs")
    def runs():
        return store.runs()

    @app.post("/api/skills")
    def local_skills(payload: ImportRequest):
        return {"skills": sorted(extract(payload.text))}

    @app.get("/api/preferences")
    def preferences():
        return {"skills": "", "boards": [], "searches": {}, "interval": 0} | store.settings()

    @app.put("/api/preferences")
    def save_preferences(payload: Preferences):
        for board in payload.boards:
            validate_board(board)
        configure(store, list(dict.fromkeys(payload.boards)), payload.skills.strip(), payload.interval)
        return preferences()

    @app.post("/api/searches")
    def save_search(payload: Saved):
        return save_watch(store, payload.name.strip(), payload.filters.model_dump(exclude={"offset", "limit"}))

    @app.delete("/api/searches")
    def delete_search(name: str):
        return save_watch(store, name)

    @app.get("/api/inbox")
    def messages(mode: Literal["live", "demo"]="live", name: str | None=None, offset: int=Query(0, ge=0)):
        return inbox(store, mode, name, offset)

    @app.post("/api/inbox/read")
    def mark_read(payload: ReadPosition):
        acknowledge(store, payload.name, payload.through)
        return {"ok": True}

    @app.get("/api/calendar.ics")
    def download_calendar(mode: Literal["live", "demo"]="live"):
        return Response(calendar(store, mode), media_type="text/calendar",
                        headers={"Content-Disposition": 'attachment; filename="follow-ups.ics"'})

    @app.post("/api/capture")
    def capture(payload: Capture):
        link = normalize_link(payload.apply_url)
        job = build_job(source="manual", board="local", external_id=link, **payload.model_dump())
        with store.lock(str(uuid4())):
            with store.tx() as db:
                existing = db.execute("SELECT id FROM jobs WHERE sample=0 AND apply_url=?", (link,)).fetchone()
            if existing:
                return {"id": existing[0], "added": False}
            store.sync([job], "manual:local", complete=False, warning="Manually added listing")
            with store.tx() as db:
                jid = db.execute("SELECT id FROM jobs WHERE sample=0 AND apply_url=?", (link,)).fetchone()[0]
            return {"id": jid, "added": True}

    @app.post("/api/import")
    def import_data(payload: ImportRequest):
        try:
            jobs, problems = parse_csv(payload.text)
        except csv.Error as exc:
            raise ValueError("Invalid CSV: "+str(exc)) from exc
        with store.lock(str(uuid4())):
            known = {r["apply_url"] for r in store.rows(False)}
            fresh = [job for job in jobs if job.apply_url not in known]
            if payload.commit and fresh:
                store.sync(fresh, "csv:local", complete=False, skipped=len(problems),
                           warning="Append-only import. No listings retired.")
        return {"valid": len(fresh), "existing": len(jobs)-len(fresh), "invalid": len(problems),
                "issues": problems[:20], "committed": payload.commit}

    @app.get("/api/jobs")
    def jobs(q: Annotated[Search, Query()]):
        rows = search(store, q)
        stats = dict(entry_level=sum(r["eligibility"] == "Entry-level" for r in rows),
                     last_24h=sum(r["recency"] in {"1h", "24h"} for r in rows),
                     applied=sum(r["status"] in {"Applied", "Interview", "Offer"} for r in rows),
                     due=sum(r["due"] for r in rows))
        return {"total": len(rows), "jobs": rows[q.offset:q.offset+q.limit], "stats": stats,
                "insights": summarize(rows, store.settings().get("skills", ""))}

    @app.get("/api/jobs/{job_id}")
    def detail(job_id: int):
        item = store.detail(job_id)
        if not item:
            raise HTTPException(404, "Job not found")
        item["apply_url"] = item["original_url"] or item["apply_url"]
        item.update(explain(item))
        return item

    @app.patch("/api/jobs/{job_id}")
    def update(job_id: int, payload: Update):
        if payload.follow_up and date.fromisoformat(payload.follow_up).isoformat() != payload.follow_up:
            raise ValueError("Use YYYY-MM-DD")
        if not store.update(job_id, **payload.model_dump()):
            raise HTTPException(404, "Job not found")
        return {"ok": True}

    @app.get("/api/export")
    def export(q: Annotated[Search, Query()]):
        return StreamingResponse(export_csv(search(store, q)), media_type="text/csv",
                                 headers={"Content-Disposition": 'attachment; filename="job-finder.csv"'})
    return app


app = create_app()
