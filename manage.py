"""CLI for local scheduling, backups, and integrity checks."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sqlite3
import sys

from pipeline import run
from search import Search, search
from store import Store, Conflict

ROOT = Path(__file__).resolve().parent


def backup(store, destination):
    dest = Path(destination)
    # Exclusive creation prevents accidental replacement of a previous snapshot.
    with dest.open("xb"):
        pass
    try:
        with store.tx() as db:
            copy = sqlite3.connect(dest)
            try:
                db.backup(copy)
                if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("Backup failed integrity check")
            finally:
                copy.close()
    except BaseException:
        dest.unlink(missing_ok=True)
        raise


def digest(store):
    output = {}
    for name, params in store.settings().get("searches", {}).items():
        if params["mode"] == "demo":
            continue
        rows = search(store, Search(**params))
        output[name] = {"count": len(rows), "due": sum(r["due"] for r in rows),
                        "top": [{k: row[k] for k in ("company", "title", "score", "apply_url", "date_kind")}
                                for row in rows[:10]]}
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=os.getenv("JOBFINDER_DB", ROOT/"data/jobs.sqlite3"))
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("sync").add_argument("boards", nargs="*")
    commands.add_parser("backup").add_argument("destination")
    commands.add_parser("check")
    commands.add_parser("digest")
    args = parser.parse_args()
    if args.action in {"backup", "check", "digest"} and not Path(args.db).is_file():
        parser.error("Database not found")
    store = Store(args.db)
    if args.action == "backup":
        backup(store, args.destination)
        print("Verified backup", args.destination)
    elif args.action == "check":
        with store.tx() as db:
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
                return 1
        print("Database integrity and foreign keys OK")
    elif args.action == "digest":
        print(json.dumps(digest(store), ensure_ascii=False, indent=2))
    else:
        boards = args.boards or store.settings().get("boards", [])
        reports = asyncio.run(run(store, boards))
        print(json.dumps(reports, indent=2))
        if any(r["state"] != "ok" for r in reports):
            return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, sqlite3.Error, ValueError, Conflict) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
