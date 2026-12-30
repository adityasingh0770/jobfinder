import asyncio
from datetime import timedelta, date
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient

from app import create_app
from exchange import cell, parse_csv
from manage import backup, digest
from models import build_job, date as parse_date, eligibility, explain, iso, now, contact, normalize_link, plain, recency
from pipeline import run
from sources import collect, parse
from store import Store, Conflict


def role(key="1", **options):
    return build_job(**(dict(source="greenhouse", board="one", external_id=key, title="Junior Developer",
                             company="Test Co", location="Mumbai", description="C++ Python Docker",
                             apply_url="https://example.org/jobs/"+key) | options))


def gh(key=1):
    return {"id": key, "title": "Junior Developer", "absolute_url": f"https://example.org/jobs/{key}"}


def lever(key):
    return {"id": str(key), "text": "Full Stack Developer", "hostedUrl": f"https://example.org/jobs/{key}"}


class Normalization(unittest.TestCase):
    def test_bad_timestamps(self):
        for raw in [0, None, "2025-01-02", "invalid", "2025-01-01T12:00:00", float("inf"), iso(now()+timedelta(days=1))]:
            self.assertIsNone(parse_date(raw))

    def test_epoch_scales(self):
        for unit in (1, 1000, 1000000):
            self.assertEqual(parse_date(str(1700000000*unit)).timestamp(), 1700000000)

    def test_exact_recency_edges(self):
        instant = now().replace(microsecond=0)
        for seconds, expected in [(3600, "1h"), (3601, "24h"), (86400, "24h"), (86401, "7d"), (604801, "older")]:
            row = role(published=iso(instant-timedelta(seconds=seconds)), date_kind="first published").as_dict()
            self.assertEqual(recency(row, instant), expected)

    def test_encoded_html(self):
        self.assertEqual(plain("&lt;p&gt;SQL&lt;/p&gt;<script>alert(1)</script> <style>x</style> Go"), "SQL Go")

    def test_url_safety(self):
        for url in ["file:///home", "https://u:p@site.com", "https://localhost/job",
                    "https://127.0.0.1/a", "https://site.com\\@local", "https://site.com:bad/a"]:
            with self.assertRaises(ValueError):
                normalize_link(url)

    def test_link_identity(self):
        self.assertNotEqual(normalize_link("https://a.com/#/jobs/1"), normalize_link("https://a.com/#/jobs/2"))
        self.assertNotEqual(normalize_link("https://a.com/?id=1"), normalize_link("https://a.com/?id=2"))
        raw="https://a.com/job/?utm_source=a&job_id=2"
        self.assertEqual(role(apply_url=raw).original_url, raw)

    def test_prior_experience(self):
        for text, expected in [("0 to 2 years of experience", "Entry-level"), ("2+ years of work experience", "Review"),
                               ("5 years of experience preferred", "Review"), ("4 years of software engineering experience","Experienced")]:
            self.assertEqual(eligibility("Developer", text, "")[0], expected)

    def test_public_contact_rules(self):
        self.assertEqual(contact("jobs@demo.org and hr@demo.org")[0],"hr@demo.org")
        self.assertFalse(contact("No outreach. "+"x"*300+" careers@demo.org")[0])

    def test_null_and_malformed(self):
        items, skipped = parse("greenhouse", "test", {"jobs":[None,gh(),gh(2)|{"title":None},gh(3)|{"id":None}]})
        self.assertEqual((len(items),skipped),(1,3))

    def test_lever_requirements(self):
        rows,_ = parse("lever","x",[lever(1)|{"lists":[{"content":"<li>5+ years of experience</li>"}]}])
        self.assertEqual(rows[0].eligibility,"Experienced")

    def test_explainable_matches(self):
        e = explain(role().as_dict(), "C++, Docker, go, C#, TypeScript")
        self.assertEqual(e["matches"],["c++","docker"])
        self.assertEqual(sum(e["breakdown"].values()),e["score"])


class Network(unittest.IsolatedAsyncioTestCase):
    async def call(self, handler, spec="greenhouse:one"):
        self.delays = []
        async def sleep(delay):
            self.delays.append(delay)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return (await collect([spec],client,sleep))[0]

    async def test_retry_rate_limit(self):
        results = [httpx.Response(429,headers={"Retry-After":"2"}),httpx.Response(200,json={"jobs":[gh()]})]
        result = await self.call(lambda req:results.pop(0))
        self.assertEqual(self.delays,[2])
        self.assertEqual(len(result["jobs"]),1)

    async def test_retry_timeout_ceiling(self):
        def handler(request):
            raise httpx.ReadTimeout("test",request=request)
        result = await self.call(handler)
        self.assertEqual(result["requests"],3)
        self.assertTrue(result["error"])

    async def test_permanent_failure(self):
        for code in (401,403,404,302):
            result = await self.call(lambda req:httpx.Response(code))
            self.assertEqual(result["requests"],1)
            self.assertTrue(result["error"])

    async def test_long_retry_after(self):
        result = await self.call(lambda req:httpx.Response(429,headers={"Retry-After":"90"}))
        self.assertTrue(result["error"])
        self.assertFalse(self.delays)

    async def test_unreadable_body(self):
        for body in (b"<html>",b'{"error":true}',b'{"jobs":null}'):
            result = await self.call(lambda req:httpx.Response(200,content=body))
            self.assertTrue(result["error"])

    async def test_size_limit(self):
        with patch("sources.MAX_BYTES",8):
            result=await self.call(lambda req:httpx.Response(200,json={"jobs":[gh()]}))
        self.assertTrue(result["error"])

    async def test_greenhouse_partial_count(self):
        result=await self.call(lambda req:httpx.Response(200,json={"jobs":[gh()],"meta":{"total":9}}))
        self.assertTrue(result["warning"])

    async def test_paginated(self):
        source=[lever(i) for i in range(204)]
        def handler(req):
            start=int(req.url.params["skip"])
            return httpx.Response(200,json=source[start:start+100])
        result=await self.call(handler,"lever:one")
        self.assertEqual((len(result["jobs"]),result["requests"]),(204,3))

    async def test_repeated_page(self):
        result=await self.call(lambda req:httpx.Response(200,json=[lever(i) for i in range(100)]),"lever:one")
        self.assertTrue(result["warning"])
        self.assertEqual(result["requests"],2)

    async def test_page_two_failure_discards_first(self):
        def handler(req):
            return httpx.Response(404) if int(req.url.params["skip"]) else httpx.Response(200,json=[lever(i) for i in range(100)])
        result=await self.call(handler,"lever:one")
        self.assertFalse(result["jobs"])
        self.assertTrue(result["error"])


class Database(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/"test.db"
        self.db=Store(self.path)
        self.db.sync([role()],"greenhouse:one")
        self.client=TestClient(create_app(self.path))
        self.addCleanup(self.client.close)

    def test_changed_link_keeps_notes(self):
        self.db.update(1,"Saved","Read docs")
        self.db.sync([role(apply_url="https://example.org/new")],"greenhouse:one")
        self.assertEqual(len(self.db.rows()),1)
        self.assertEqual(self.db.detail(1)["notes"],"Read docs")
        self.assertEqual(self.db.detail(1)["history"][0]["event"],"Listing changed")

    def test_mirror_fallback(self):
        self.db.sync([role(board="two")],"greenhouse:two")
        for _ in range(2):
            self.db.sync([],"greenhouse:one")
        self.assertEqual(self.db.detail(1)["active"],1)
        self.assertEqual(self.db.detail(1)["board"],"two")

    def test_reopen_with_state(self):
        self.db.update(1,"Applied","test")
        for _ in range(2):
            self.db.sync([],"greenhouse:one")
        report=self.db.sync([role()],"greenhouse:one")
        self.assertEqual(report["restored"],1)
        self.assertEqual(self.db.detail(1)["status"],"Applied")

    def test_noop_resync(self):
        original=self.db.detail(1)
        self.db.sync([role()],"greenhouse:one")
        self.assertEqual(original["history"],self.db.detail(1)["history"])

    def test_collision_rolls_back(self):
        self.db.sync([role(),role("2")],"greenhouse:one")
        with self.assertRaises(Conflict):
            self.db.sync([role("3"),role(apply_url=role("2").apply_url)],"greenhouse:one")
        self.assertEqual(len(self.db.rows()),2)

    def test_overlap_and_release(self):
        with self.db.lock("A"):
            with self.assertRaises(Conflict):
                with Store(self.path).lock("B"):
                    self.fail("Lease incorrectly issued")
        with self.db.lock("B"):
            pass

    def test_edit_conflict(self):
        self.db.update(1,"Applied","first",0)
        response=self.client.patch("/api/jobs/1",json={"status":"Saved","notes":"second","revision":0})
        self.assertEqual(response.status_code,409)
        self.assertEqual(self.db.detail(1)["notes"],"first")

    def test_verified_backup(self):
        dest=self.path.with_suffix(".bak")
        backup(self.db,dest)
        self.assertEqual(Store(dest).rows(),self.db.rows())
        with self.assertRaises(FileExistsError):
            backup(self.db,dest)

    def test_bad_status_or_date(self):
        for record in [dict(status="bad"),dict(status="Applied",follow_up="2025-02-30")]:
            self.assertEqual(self.client.patch("/api/jobs/1",json=record|{"revision":0,"notes":""}).status_code,422)

    def test_due_and_terminal(self):
        self.db.update(1,"Applied","",follow_up="2023-01-02")
        self.assertEqual(self.client.get("/api/jobs?due=true").json()["total"],1)
        self.db.update(1,"Rejected","")
        self.assertEqual(self.client.get("/api/jobs?due=true").json()["total"],0)

    def test_import_preview_and_repeat(self):
        text="Tracker\nCompany,Role,Direct apply / role link\nX,Engineer,https://test.org/x\nX,QA,invalid\n"
        result=self.client.post("/api/import",json={"text":text}).json()
        self.assertEqual((result["valid"],result["invalid"],len(self.db.rows())),(1,1,1))
        for _ in range(2):
            self.client.post("/api/import",json={"text":text,"commit":True})
        self.assertEqual(len(self.db.rows()),2)

    def test_import_demo_excluded(self):
        records, issues=parse_csv("company,title,apply_url,sample\nX,Y,https://example.org,1")
        self.assertFalse(records)
        self.assertTrue(issues)

    def test_sheet_formulas(self):
        for raw in ("=X","  @X","\t-X","\r+SUM(A1)","\ufeff=abc"):
            self.assertTrue(cell(raw).startswith("'"))

    def test_saved_search_roundtrip(self):
        saved={"name":"Local","filters":{"keyword":"Python","match":"all"}}
        self.client.post("/api/searches",json=saved)
        self.assertEqual(digest(self.db)["Local"]["count"],1)
        self.assertEqual(self.client.delete("/api/searches?name=Local").json(),{})

    def test_profile_does_not_hide_jobs(self):
        self.client.put("/api/preferences",json={"skills":"Rust, Docker"})
        result=self.client.get("/api/jobs?profile=true").json()["jobs"][0]
        self.assertEqual(result["matches"],["docker"])
        self.assertEqual(result["missing"],["rust"])

    def test_filter_logic(self):
        for query, count in [("keyword=python+rust&match=all",0),("keyword=python+rust",1),
                             ("location=Pune,Mumbai",1),("exclude=junior",0),("strict=true",0)]:
            self.assertEqual(self.client.get("/api/jobs?"+query).json()["total"],count)

    def test_cross_origin(self):
        self.assertEqual(self.client.post("/api/demo",headers={"Origin":"https://another.example"}).status_code,403)
        self.assertEqual(self.client.get("/",headers={"Host":"untrusted.example"}).status_code,400)

    def test_multi_source_end_to_end(self):
        def handler(request):
            if "ashby" in request.url.host:
                return httpx.Response(200,json={"jobs":[{"title":"Junior Data Analyst","jobUrl":"https://ashby.example/1",
                    "publishedAt":iso(now()-timedelta(minutes=30)),"location":"Remote"}]})
            if "lever" in request.url.host:
                return httpx.Response(404)
            return httpx.Response(200,json={"jobs":[gh(),None]})
        async def flow():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                return await run(self.db,["ashby:x","greenhouse:one","lever:y"],client)
        results=asyncio.run(flow())
        self.assertEqual([r["state"] for r in results],["ok","partial","failed"])
        self.assertEqual(self.client.get("/api/jobs?window=1h").json()["total"],1)
        self.assertEqual(self.client.get("/api/jobs?window=1h&strict=true").json()["total"],0)
        self.assertIn("Junior Data Analyst",self.client.get("/api/export?window=1h").text)
        self.assertEqual(len(self.db.runs()),4)
