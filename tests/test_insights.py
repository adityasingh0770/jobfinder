import unittest
from insights import extract, summarize
from pathlib import Path
from tempfile import TemporaryDirectory
from fastapi.testclient import TestClient
from app import create_app


class Insights(unittest.TestCase):
    def test_boundaries(self):
        self.assertEqual(extract("JavaScript, NoSQL, Django, C++ and C#"), {"JavaScript", "Django", "C++", "C#"})

    def test_aliased_skills(self):
        self.assertEqual(extract("K8s, Kubernetes, sklearn, scikit-learn, NextJS"), {"Kubernetes", "scikit-learn", "Next.js"})

    def test_count_once(self):
        signals = sorted(extract("Docker Docker Python"))
        data = summarize([{"signals": signals}, {"signals": ["Docker"]}], "Docker")
        self.assertEqual(data[0], {"skill": "Docker", "jobs": 2, "listed": True})
        self.assertFalse(data[1]["listed"])

    def test_private_text(self):
        with TemporaryDirectory() as temp, TestClient(create_app(Path(temp)/"db")) as api:
            response = api.post("/api/skills",json={"text":"Private example name. Python and REST APIs"})
            self.assertEqual(response.json()["skills"],["Python","REST"])
            self.assertEqual(api.get("/api/preferences").json()["skills"],"")

    def test_whole_result_set(self):
        with TemporaryDirectory() as temp, TestClient(create_app(Path(temp)/"db")) as api:
            api.post("/api/demo")
            first = api.get("/api/jobs?mode=demo&limit=1").json()
            self.assertEqual(first["insights"], api.get("/api/jobs?mode=demo").json()["insights"])
            self.assertEqual(len(first["jobs"]),1)

    def test_profile_alias_and_phrase(self):
        with TemporaryDirectory() as temp, TestClient(create_app(Path(temp)/"db")) as api:
            api.post("/api/demo")
            api.put("/api/preferences", json={"skills": "Postgres, Power BI"})
            row=api.get("/api/jobs?mode=demo&keyword=backend&profile=true").json()["jobs"][0]
            self.assertEqual(row["matches"], ["postgres"])
            self.assertEqual(row["missing"], ["power bi"])

    def test_update_revision_required(self):
        with TemporaryDirectory() as temp, TestClient(create_app(Path(temp)/"db")) as api:
            api.post("/api/demo")
            response=api.patch("/api/jobs/1",json={"status":"Applied","notes":""})
            self.assertEqual(response.status_code,422)
