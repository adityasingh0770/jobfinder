# Job Finder

A personal job search dashboard for software, AI/ML and data roles. Search employer feeds, compare listings with your skills, and keep application history in one local SQLite database. Each result shows its source and the evidence behind its ranking.

**Stack** · Python 3.11+ · FastAPI · HTTPX · SQLite · JavaScript · Docker · GitHub Actions

## Run locally

From the extracted folder, run **start.bat** on Windows with the Python launcher installed, or **sh start.sh** on macOS/Linux. The launcher creates a virtual environment and installs the dependencies. Open **http://127.0.0.1:8000**. The first setup requires internet access. No job-board API keys are needed.

Alternatively, run with Docker Compose:

```sh
docker compose up --build
```

Or use an existing Python environment:

```sh
python -m pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

### From a job search to a follow-up

For an offline tour after installation, choose **Try demo**. The eight fictional listings stay separate from live jobs. Choose **Exit demo** before setting up your search.

1. In **Explore**, choose filters and **Save search**. Try `Python, SQL` with any-keyword matching and `Mumbai, Bengaluru` for location. Leave filters empty to see every new listing in your first sync.
2. Open **Sync boards**. Paste a company board link or choose **Add examples**. Enter your skills or extract suggestions from pasted résumé text. Select an optional refresh interval and click **Save & sync**. Review each board's result, then close the dialog.
3. Open **Inbox** to see matches added since you saved the search. Mark the group reviewed when finished. This clears the whole group, including later pages. **Explore** still shows existing jobs. Use **Rank by my skills** and expand **Skills across these results** to compare requirements.
4. Open a role and check the **Employer listing**. Apply on the employer's website. Back in Job Finder, choose **Mark applied**, **Follow up in 7 days**, add a note and click **Save changes**. **Applications** retains tracked roles even if the feed drops them.
5. Check **Inbox** for follow-ups and use **Download calendar** to import an all-day event for each open follow-up. The file omits notes. It is a snapshot, so later edits need to be reflected in your calendar separately.

For an opening on any other site, use **Add job**. Paste the application link and enter the company and role. The server stores the details without fetching that URL. Adding an existing link reopens the original record. **Import CSV** previews a whole tracker. **Export CSV** includes private notes for all filtered matches.

## Where the jobs come from

The three integrations use public company-scoped APIs. Paste an HTTPS link from `job-boards.greenhouse.io`, `boards.greenhouse.io`, `jobs.lever.co` or `jobs.ashbyhq.com`, or enter a board ID as shown below. A link to one posting on those hosts selects the employer's whole board. Coverage depends on your configured boards. The examples in Preferences are starting points and may change or return errors.

| Source | Board input | Time used by the app |
| --- | --- | --- |
| [Greenhouse](https://docs.greenhouse.io/job-board) | `greenhouse:company` | First publication when available. Updates alone stay outside hourly filters. |
| [Lever](https://github.com/lever/postings-api) | `lever:company` | Created time shown separately when present. Publication time stays unverified. |
| [Ashby](https://developers.ashbyhq.com/docs/public-job-posting-api) | `ashby:company` | Last publication, which can include reposts. |
| Local CSV | Import a UTF-8 file | Publication date stays unknown. |

**First publication only** excludes last-published timestamps. **Recently found** uses local discovery time. A new sync does not establish when a vacancy was originally posted.

For imports, export one workbook sheet to CSV. The preview recognizes common tracker headings and reports bad rows. It skips duplicate application links, existing jobs and demo rows. Imported jobs remain in the local list until the database is replaced. Their availability needs manual verification.

```csv
company,title,apply_url,location,description
Example,Graduate Developer,https://example.org/openings/1,"Mumbai, India","Python, FastAPI, SQL"
```

## Architecture

```mermaid
flowchart LR
  A[Greenhouse / Lever / Ashby] --> B[Async fetch and validation]
  B --> C[Normalize and classify]
  F[CSV preview / Add job] --> C
  T[Opt-in timer or CLI] --> B
  C --> D[(SQLite snapshots and applications)]
  D --> E[Filters and explainable ranking]
  P[Local skills profile] --> E
  E --> U[Dashboard]
  E --> X[CSV and CLI digest]
  E --> I[Saved search inbox]
  I --> U
  D --> G[Follow-up calendar]
  U -->|Versioned edits| D
  B --> H[Sync history]
```

- **Acquisition** · Four concurrent boards, bounded retries, request timeouts, Lever pagination and a per-board deadline. Unsupported feeds fail independently.
- **Reconciliation** · Provider IDs retain identity when URLs change. Canonical links join mirrors. Two complete absences per source are required before archival. User notes and stages survive refreshes.
- **Ranking** · Each role exposes its experience, publication and relevance points. A first-year requirement triggers review. Unknown employment or experience needs a human check.
- **Skills** · A local dictionary recognizes aliases and multiword skills. The breakdown counts each listed skill once per role across the full filtered set. Mentions can include optional skills.
- **Tracking** · Seven stages, follow-up dates, activity history and optimistic concurrency. A stale tab receives HTTP 409. Reopen the listing before retrying.
- **Operations** · CLI sync, saved-search digests, consistent SQLite backup, integrity checks, and CI jobs for Python, Chromium and Docker.

See [Engineering notes](docs/ENGINEERING.md) for identity rules, error handling, score calculations, limitations and trade-offs.

## CLI and scheduling

```sh
python manage.py sync
python manage.py sync greenhouse:airbnb lever:hevodata ashby:secfix
python manage.py digest
python manage.py check
python manage.py backup my-backup.db
```

**Automatic refresh** is off by default. Choose 30 minutes to one day in Preferences. The local server must be running, but you can close the browser. A missed interval triggers one refresh on restart. Check **Sync history** for the next run and board errors. Open **Inbox** or click **Refresh inbox** to see changes. There is no email delivery or automatic application submission.

The first command uses boards saved in Preferences. The digest prints up to ten results per saved live search, counts and follow-ups due. To refresh when the server is stopped, use a local task scheduler or cron to invoke the sync command with an absolute path to the virtual environment's Python interpreter and manage.py.

The default database is `data/jobs.sqlite3`. Set `JOBFINDER_DB` to change it. Use a fresh backup filename. To restore, stop the app, keep the existing database and its sidecar files together, and point `JOBFINDER_DB` at a copy of the verified backup before restarting. Keep backups private.

## Verify the project

```sh
python -m unittest discover -s tests -v
python benchmark.py --rows 10000
node --check static/app.js
```

The Python suite uses synthetic fixtures, isolated temporary databases and mocked HTTP. The benchmark imports synthetic records and replays the same batch, checking for new duplicates. See [validation notes](docs/VALIDATION.md).

Optional browser workflow:

```sh
python -m pip install playwright
python -m playwright install chromium
python -m tests.browser_smoke
```

For an independent public-feed check, run `python -m tests.live_feeds`. This requires internet access and uses a temporary database.

API documentation is available at **http://127.0.0.1:8000/docs**. The browser workflow uses a temporary database. No job applications or emails are sent.

## Privacy and scope

Keep this single-user app on loopback. The database, backups and exports are unencrypted. Anyone with access to the service or local files can see application notes. Resume text is processed by the local server. Only saved skill selections are stored. Contact extraction relies on public role-based inboxes in descriptions and shows supporting text. Check contact restrictions yourself. No phone scraping, guessed addresses or automatic outreach.

This project has no affiliation with the integrated providers. Check each provider's terms before wider deployment or redistribution.
