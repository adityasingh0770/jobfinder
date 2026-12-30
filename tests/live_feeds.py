"""Opt-in check against public employer job boards. No private data or applications."""
import asyncio
import tempfile
from pathlib import Path

from pipeline import run
from search import Search, search
from store import Store

BOARDS = {
    "greenhouse": ("airbnb", "gitlab"),
    "lever": ("hevodata", "ion"),
    "ashby": ("secfix", "linear"),
}


async def check():
    with tempfile.TemporaryDirectory() as directory:
        store = Store(Path(directory)/"public.db")
        pending = set(BOARDS)
        for index in range(2):
            if not pending:
                break
            specs = [f"{provider}:{BOARDS[provider][index]}" for provider in sorted(pending)]
            for report in await run(store, specs):
                print(report, flush=True)
                provider = report["board"].split(":")[0]
                if report["received"] and report["state"] == "ok":
                    pending.remove(provider)
        rows = search(store, Search())
        print(f"{len(rows)} unique listings across {len(BOARDS)-len(pending)} verified providers")
        assert rows and all(r["apply_url"].startswith(("https://", "http://")) for r in rows)
        if pending:
            raise RuntimeError("No complete nonempty snapshot for " + ", ".join(sorted(pending)))


if __name__ == "__main__":
    asyncio.run(check())
