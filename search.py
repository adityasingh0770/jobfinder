"""Identical filtering for interactive search, saved searches and CSV export."""
from insights import extract
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from models import explain, recency, now


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid")
    keyword: str = Field("", max_length=250)
    exclude: str = Field("", max_length=160)
    match: Literal["any", "all"] = "any"
    location: str = Field("", max_length=120)
    category: str = Field("", max_length=40)
    level: str = Field("", max_length=40)
    window: Literal["any", "1h", "24h", "7d", "unknown"] = "any"
    strict: bool = False
    status: str = Field("", max_length=40)
    mode: Literal["live", "demo"] = "live"
    archived: bool = False
    workplace: str = Field("", max_length=30)
    source: str = Field("", max_length=30)
    sort: Literal["rank", "published", "discovered", "followup"] = "rank"
    due: bool = False
    tracked: bool = False
    profile: bool = False
    contact: bool = False
    offset: int = Field(0, ge=0)
    limit: int = Field(50, ge=1, le=200)


BANDS = {"1h": {"1h"}, "24h": {"1h", "24h"}, "7d": {"1h", "24h", "7d"}, "unknown": {"unknown"}}
CLOSED = ("Rejected", "Withdrawn", "Offer")


def search(store, query, at=None, after=0, through=None):
    q = query
    current = at or now()
    today = current.astimezone().date().isoformat()
    skills = store.settings().get("skills", "") if q.profile else ""
    filters = dict(eligibility=q.level, category=q.category, status=q.status, workplace=q.workplace, source=q.source)
    locations = [s.strip().casefold() for s in q.location.split(",") if s.strip()]
    excludes = [s.strip().casefold() for s in q.exclude.split(",") if s.strip()]
    output = []
    for row in store.rows(q.mode == "demo", q.archived, filters, after, through):
        if q.tracked and row["status"] == "Not applied":
            continue
        if q.contact and not row["email"]:
            continue
        row["due"] = bool(row["follow_up"] and row["follow_up"] <= today and row["status"] not in CLOSED)
        if q.due and not row["due"]:
            continue
        if locations and not any(s in row["location"].casefold() for s in locations):
            continue
        if any(s in row["title"].casefold() for s in excludes):
            continue
        if q.strict and row["date_kind"] != "first published":
            continue
        band = recency(row, current)
        if q.window in BANDS and band not in BANDS[q.window]:
            continue
        match = explain(row, q.keyword, current)
        if q.keyword.strip() and (not match["matches"] or (q.match == "all" and match["missing"])):
            continue
        row["signals"] = sorted(extract(row["title"]+" "+row["description"]))
        row.update(explain(row, skills, current, profile=True) if skills.strip() else match)
        row["recency"] = band
        row["publication"] = row["date_at"] if band != "unknown" else ""
        row["apply_url"] = row["original_url"] or row["apply_url"]
        row["description"] = row["description"][:420]
        output.append(row)
    keys = {
        "rank": lambda r: (r["score"], r["publication"], r["id"]),
        "published": lambda r: (r["publication"], r["score"], r["id"]),
        "discovered": lambda r: (r["first_seen"], r["id"]),
        "followup": lambda r: (r["follow_up"] or "9999-12-31", r["id"]),
    }
    return sorted(output, key=keys[q.sort], reverse=q.sort != "followup")
