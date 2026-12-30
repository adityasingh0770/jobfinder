"""Regression tests for the full local discovery-to-follow-up workflow."""
import asyncio
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient
import httpx
from app import create_app
from models import now
from store import Store
from workflow import claim_due, tick


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name)/"personal.db"
        self.store = Store(self.db)
        self.api = TestClient(create_app(self.db))
        self.addCleanup(self.api.close)

    def capture(self, key, **fields):
        payload = {"title":"Junior Software Engineer", "company":"Example",
                   "apply_url":f"https://example.org/jobs/{key}", "description":"Python and Docker"}
        response = self.api.post("/api/capture", json=payload | fields)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def watch(self, name="Dev", **filters):
        self.api.post("/api/searches",json={"name":name, "filters":filters})

    def test_new_matching_only(self):
        self.capture("before")
        self.watch(keyword="Python")
        self.capture("after")
        self.capture("unrelated", description="Ruby")
        results = self.api.get("/api/inbox").json()
        self.assertEqual(results["groups"][0]["count"], 1)
        self.assertEqual(results["groups"][0]["jobs"][0]["id"], 2)

    def test_no_lost_alert_during_ack(self):
        self.watch()
        self.capture("A")
        cutoff = self.api.get("/api/inbox").json()["through"]
        self.capture("B")
        self.api.post("/api/inbox/read", json={"name":"Dev", "through":cutoff})
        self.assertEqual(self.api.get("/api/inbox").json()["groups"][0]["jobs"][0]["id"], 2)

    def test_marker_never_goes_back(self):
        self.watch()
        self.capture("A")
        for pos in (1, 0):
            self.api.post("/api/inbox/read",json={"name":"Dev","through":pos})
        self.assertEqual(self.api.get("/api/inbox").json()["groups"][0]["count"],0)
        self.assertEqual(self.api.post("/api/inbox/read",json={"name":"Dev","through":200}).status_code,422)

    def test_alert_persistence_and_demo_separation(self):
        self.watch()
        self.api.post("/api/demo")
        self.capture("A")
        with TestClient(create_app(self.db)) as reopened:
            self.assertEqual(reopened.get("/api/inbox").json()["groups"][0]["count"],1)
            self.assertFalse(reopened.get("/api/inbox?mode=demo").json()["groups"])

    def test_paged_inbox(self):
        self.watch()
        for i in range(12):
            self.capture(i)
        data=self.api.get("/api/inbox?name=Dev&offset=10").json()
        self.assertEqual(len(data["groups"][0]["jobs"]),2)

    def test_remove_and_recreate_search(self):
        self.watch()
        self.capture("A")
        self.api.delete("/api/searches?name=Dev")
        self.watch()
        self.assertFalse(self.api.get("/api/inbox").json()["groups"][0]["jobs"])

    def test_manually_captured_duplicate_preserves_state(self):
        job=self.capture("a")
        self.api.patch("/api/jobs/1", json={"revision":0,"status":"Saved","notes":"keep"})
        copy=self.capture("a?utm_source=test")
        self.assertFalse(copy["added"])
        self.assertEqual(copy["id"],job["id"])
        self.assertEqual(self.store.detail(1)["notes"],"keep")

    def test_invalid_manual_link(self):
        self.assertEqual(self.api.post("/api/capture",json={
            "title":"Developer","company":"Demo","apply_url":"javascript:alert(1)"}).status_code,422)

    def test_calendar_boundaries(self):
        self.capture("x", company="Engineering, India; " + "श"*55)
        self.api.patch("/api/jobs/1", json={"revision":0,"status":"Applied","notes":"PRIVATE","follow_up":"2024-03-01"})
        result=self.api.get("/api/calendar.ics")
        self.assertIn("DTSTART;VALUE=DATE:20240301",result.text)
        self.assertIn(r"Engineering\, India\;",result.text)
        self.assertNotIn("PRIVATE", result.text)
        self.assertTrue(all(len(line)<=75 for line in result.content.split(b"\r\n")))
        self.assertEqual(self.api.get("/api/inbox").json()["due_count"],1)
        self.api.patch("/api/jobs/1", json={"revision":1,"status":"Withdrawn","notes":"","follow_up":"2024-03-01"})
        self.assertNotIn("VEVENT", self.api.get("/api/calendar.ics").text)
        self.assertEqual(self.api.get("/api/inbox").json()["due_count"],0)

    def test_scheduler_disabled_by_default(self):
        self.assertFalse(claim_due(self.store, now()+timedelta(days=20)))
        for invalid in ({"interval":30,"boards":[]},{"interval":1,"boards":["lever:x"]}):
            self.assertEqual(self.api.put("/api/preferences", json=invalid).status_code,422)

    def test_claimed_once_across_workers(self):
        self.api.put("/api/preferences",json={"interval":60,"boards":["ashby:dev"]})
        future=now()+timedelta(minutes=61)
        self.assertFalse(claim_due(self.store,now()))
        self.assertEqual(claim_due(self.store, future),["ashby:dev"])
        self.assertFalse(claim_due(Store(self.db), future))
        self.api.put("/api/preferences",json={"interval":0,"boards":[]})
        self.assertFalse(claim_due(self.store,future+timedelta(days=7)))

    def test_scheduled_feed_to_follow_up(self):
        self.watch(keyword="Python")
        self.api.put("/api/preferences",json={"interval":30, "boards":["greenhouse:dev"]})
        def feed(req):
            return httpx.Response(200,json={"jobs":[{"id":1,"title":"Junior Python Developer",
                "absolute_url":"https://example.org/1","company_name":"Test"}]})
        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(feed)) as client:
                return await tick(self.store, client, now()+timedelta(minutes=31))
        self.assertEqual(asyncio.run(run())[0]["added"],1)
        alert=self.api.get("/api/inbox").json()["groups"][0]["jobs"][0]
        response=self.api.patch(f'/api/jobs/{alert["id"]}',json={"revision":alert["revision"],
            "status":"Applied","notes":"Review","follow_up":"2023-01-01"})
        self.assertTrue(response.json()["ok"])
        self.assertEqual(self.api.get("/api/inbox").json()["due_count"],1)
        self.assertIn("Junior Python Developer",self.api.get("/api/calendar.ics").text)

    def test_canonical_board_links(self):
        boards = ["https://job-boards.greenhouse.io/airbnb/jobs/1?source=private",
                  "https://boards.greenhouse.io/airbnb/", "greenhouse:airbnb",
                  "https://jobs.lever.co/Example/abc/apply", "https://jobs.ashbyhq.com/acme"]
        result = self.api.put("/api/preferences", json={"boards": boards})
        self.assertEqual(result.json()["boards"], ["greenhouse:airbnb", "lever:Example", "ashby:acme"])
        self.assertNotIn("private", str(self.store.settings()))

    def test_unsupported_links_rejected_before_sync(self):
        for spec in ("https://jobs.lever.co.evil.example/org", "https://example.org@jobs.lever.co/org",
                     "http://jobs.ashbyhq.com/org", "https://boards.greenhouse.io/embed/job_app",
                     "https://jobs.lever.co/", "https://jobs.lever.co/%2F", "https://jobs.lever.co/../"):
            with self.subTest(spec=spec):
                self.assertEqual(self.api.post("/api/sync",json={"boards":[spec]}).status_code,422)
        self.assertFalse(self.store.runs())

    def test_link_and_slug_use_one_provider_request(self):
        calls = []
        def feed(req):
            calls.append(str(req.url))
            return httpx.Response(200, json={"jobs":[]})
        async def sync():
            from pipeline import run
            async with httpx.AsyncClient(transport=httpx.MockTransport(feed)) as client:
                return await run(self.store, ["https://jobs.ashbyhq.com/x/123?private=1", "ashby:x"], client)
        reports = asyncio.run(sync())
        self.assertEqual(calls, ["https://api.ashbyhq.com/posting-api/job-board/x"])
        self.assertEqual(reports[0]["board"], "ashby:x")
