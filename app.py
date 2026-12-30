"""Loopback-only personal job search API."""
import csv
from datetime import date
import os
from pathlib import Path
from typing import Annotated, Literal
from insights import summarize, extract
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from demo import examples
from exchange import export_csv, parse_csv
from pipeline import run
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


class Preferences(BaseModel):
    skills: str = Field(default="", max_length=250)
    boards: list[str] = Field(default_factory=list, max_length=20)


class Saved(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    filters: Search


class ImportRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2_000_000)
    commit: bool = False


def create_app(db_path=None, client=None):
    app = FastAPI(title="Job Finder", version="2.0.0")
    store = Store(db_path or os.getenv("JOBFINDER_DB", str(ROOT/"data/jobs.sqlite3")))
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
        return {"skills": "", "boards": [], "searches": {}} | store.settings()

    @app.put("/api/preferences")
    def save_preferences(payload: Preferences):
        for board in payload.boards:
            validate_board(board)
        store.save("boards", list(dict.fromkeys(payload.boards)))
        store.save("skills", payload.skills.strip())
        return preferences()

    @app.post("/api/searches")
    def save_search(payload: Saved):
        name = payload.name.strip()
        searches = store.settings().get("searches", {})
        if not name or (len(searches) >= 30 and name not in searches):
            raise ValueError("Enter a search name. Maximum 30 saved searches.")
        searches[name] = payload.filters.model_dump(exclude={"offset", "limit"})
        store.save("searches", searches)
        return searches

    @app.delete("/api/searches")
    def delete_search(name: str):
        searches = store.settings().get("searches", {})
        searches.pop(name, None)
        store.save("searches", searches)
        return searches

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
