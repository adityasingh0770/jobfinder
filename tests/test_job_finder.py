import asyncio
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
import httpx
from fastapi.testclient import TestClient
from models import build_job, normalize_link, recency, score, now, iso, contact, eligibility
from sources import parse, collect, validate_board
from store import Store
from app import create_app

def job(**overrides):
    values = dict(source="greenhouse",board="company",external_id="1",company="Example",
        title="Junior Software Engineer",location="Mumbai, India",description="Python and SQL. careers@example.org.",
        apply_url="https://example.org/jobs/1",published=iso(now()-timedelta(minutes=30)),date_kind="first published")
    return build_job(**(values|overrides))

class ModelTests(unittest.TestCase):
    def test_canonical_url(self):
        self.assertEqual(normalize_link("https://EXAMPLE.org/job/1/?utm_source=x&gh_jid=1#apply"),"https://example.org/job/1?gh_jid=1")
    def test_bad_url(self):
        with self.assertRaises(ValueError): normalize_link("javascript:alert(1)")
    def test_date_integrity(self):
        self.assertEqual(recency(job().as_dict()),"1h")
        self.assertEqual(recency(job(date_kind="updated").as_dict()),"unknown")
        self.assertEqual(recency(job(published=None).as_dict()),"unknown")
        self.assertEqual(recency(job(published=iso(now()-timedelta(hours=5))).as_dict()),"24h")
    def test_classification(self):
        self.assertEqual(eligibility("Senior Software Engineer","", "FullTime")[0],"Experienced")
        self.assertEqual(eligibility("Junior AI Engineer","3+ years experience", "FullTime")[0],"Experienced")
        self.assertEqual(eligibility("AI Intern","", "Intern")[0],"Not full-time")
        self.assertEqual(eligibility("Developer","0–2 years experience", "FullTime")[0],"Entry-level")
    def test_contacts(self):
        self.assertEqual(contact("Apply via careers@example.org.")[0],"careers@example.org")
        self.assertEqual(contact("For accommodation, hr@example.org")[0],"")
        self.assertEqual(contact("Contact John at john@example.org")[0],"")
    def test_rank(self):
        fresh=job().as_dict()
        old=job(published=iso(now()-timedelta(days=20))).as_dict()
        self.assertGreater(score(fresh,"python")[0],score(old,"python")[0])
        self.assertEqual(score(fresh,"Python")[1],["python"])

class AdapterTests(unittest.TestCase):
    def test_greenhouse(self):
        result, skipped=parse("greenhouse","x",{"jobs":[{"id":1,"title":"Junior Software Engineer","location":{"name":"India"},"content":"&lt;p&gt;Python&lt;/p&gt;","absolute_url":"https://example.org/1","updated_at":iso(now()-timedelta(hours=2))}]})
        self.assertEqual(result[0].description,"Python")
        self.assertEqual(result[0].date_kind,"updated")
        self.assertEqual(skipped,0)
    def test_lever(self):
        result,_=parse("lever","x",[{"id":"1","text":"Data Analyst","categories":{"location":"Bengaluru","commitment":"Full-time"},"descriptionPlain":"SQL","applyUrl":"https://example.org/2","createdAt":int(now().timestamp()*1000)}])
        self.assertEqual(result[0].category,"Data")
        self.assertEqual(recency(result[0].as_dict()),"unknown")
    def test_ashby(self):
        result,skipped=parse("ashby","x",{"jobs":[{"title":"Junior ML Engineer","location":"India","jobUrl":"https://example.org/3","applyUrl":"https://example.org/3/apply","publishedAt":iso(now()-timedelta(hours=2)),"employmentType":"FullTime","isListed":True},{"isListed":False},{"title":""}]})
        self.assertEqual(len(result),1)
        self.assertEqual(skipped,1)
        self.assertEqual(recency(result[0].as_dict()),"24h")
    def test_invalid_board(self):
        for value in ("http://example.org","greenhouse:../../x","ashby:x?foo"):
            with self.assertRaises(ValueError): validate_board(value)
    def test_partial_failure(self):
        async def run():
            async def handler(request):
                if "lever" in request.url.host: return httpx.Response(404)
                return httpx.Response(200,json={"jobs":[]})
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                return await collect(["greenhouse:example","lever:bad","greenhouse:example"],client)
        results=asyncio.run(run())
        self.assertEqual(len(results),2)
        self.assertEqual(sum(bool(x["error"]) for x in results),1)

class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/"db.sqlite3"
        self.store=Store(self.path)
    def tearDown(self): self.tmp.cleanup()
    def test_upsert_preserves_state(self):
        self.store.sync([job()],"greenhouse:company")
        row=self.store.rows()[0]
        self.store.update(row["id"],"Applied","Interview prep")
        self.store.sync([job(title="Junior Backend Engineer",apply_url="https://example.org/jobs/1?utm_source=feed")],"greenhouse:company")
        rows=self.store.rows()
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["status"],"Applied")
        self.assertEqual(rows[0]["notes"],"Interview prep")
        self.assertEqual(rows[0]["title"],"Junior Backend Engineer")
    def test_archive_only_complete(self):
        self.store.sync([job()],"greenhouse:company")
        self.store.sync([],"greenhouse:company",complete=False)
        self.assertEqual(self.store.rows()[0]["active"],1)
        self.store.sync([],"greenhouse:company",complete=True)
        self.assertEqual(self.store.rows()[0]["active"],1)
        self.store.sync([],"greenhouse:company",complete=True)
        self.assertEqual(self.store.rows()[0]["active"],0)
    def test_api_filters_tracking_and_export(self):
        self.store.sync([job()],"greenhouse:company")
        with TestClient(create_app(self.path)) as client:
            self.assertEqual(client.get("/api/health").json()["status"],"ok")
            self.assertEqual(client.get("/").status_code,200)
            self.assertEqual(client.get("/api/jobs?keyword=python&window=1h").json()["total"],1)
            self.assertEqual(client.get("/api/jobs?keyword=rust").json()["total"],0)
            row=client.get("/api/jobs").json()["jobs"][0]
            self.assertEqual(client.patch(f"/api/jobs/{row['id']}",json={"status":"Saved","notes":"=BAD","revision":0}).status_code,200)
            self.assertIn("'=BAD",client.get("/api/export").text)
            self.assertEqual(client.get("/api/jobs?status=Saved").json()["total"],1)
            self.assertEqual(client.post("/api/demo").status_code,200)
            self.assertEqual(client.get("/api/jobs?mode=demo").json()["total"],8)
            self.assertEqual(client.get("/api/jobs").json()["total"],1)
            self.assertEqual(client.post("/api/sync",json={"boards":["bad:x"]}).status_code,422)

if __name__=="__main__": unittest.main()
