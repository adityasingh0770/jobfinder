"""Repeatable synthetic smoke benchmark, not a production SLA or live listing count."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
from statistics import median
import tempfile
from time import perf_counter

from demo import examples
from search import Search, search
from store import Store


def measure(n):
    fixtures = examples()
    records = [replace(fixtures[i % len(fixtures)], external_id=str(i),
                       apply_url=f"https://example.org/jobs/{i}", original_url=f"https://example.org/jobs/{i}")
               for i in range(n)]
    with tempfile.TemporaryDirectory() as temp:
        db = Store(Path(temp)/"bench.db")
        start = perf_counter()
        initial = db.sync(records, "demo:examples")
        loaded = perf_counter()
        replay = db.sync(records, "demo:examples")
        repeated = perf_counter()
        assert initial["added"] == n
        assert replay["added"] == replay["changed"] == 0
        assert len(db.rows(True)) == n
        samples = []
        for _ in range(5):
            start_query = perf_counter()
            rows = search(db, Search(mode="demo", keyword="Python, SQL", level="Entry-level"))
            samples.append((perf_counter()-start_query)*1000)
        return dict(synthetic_rows=n, added=initial["added"], duplicates_after_replay=replay["added"],
                    initial_ms=round((loaded-start)*1000), replay_ms=round((repeated-loaded)*1000),
                    matches=len(rows), median_search_ms=round(median(samples),1))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=10000)
    args = parser.parse_args()
    if not 1 <= args.rows <= 100000:
        parser.error("Use 1 to 100000 rows")
    print(json.dumps(measure(args.rows), indent=2))
