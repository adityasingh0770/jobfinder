# Engineering notes

## Reconciliation invariants

The `jobs` table holds the current display record and user-owned state. The `listings` table holds one normalized snapshot per provider, board and external ID. Each listing references a job. The unique key on jobs pairs the canonical URL with the demo flag.

1. Look up the source identity and canonical link inside a write transaction.
2. An existing ID with a changed URL keeps the original application. An unseen ID with an existing URL becomes a mirror. Conflicting matches abort the board transaction.
3. Update seen records. Only a complete response increments misses for missing records. A complete empty response counts as one absence. A malformed or truncated response may add valid rows without retiring records.
4. Choose a remaining source by fewest misses, newest observation and stable tie-breakers. Archive when all mirrors have two misses. Reappearances restore the original job and history.
5. Write the board report in the same transaction. A rejected identity collision rolls back before a separate failure report is recorded.

Identity cannot be guaranteed when both ID and link change. Shared generic careers URLs can merge distinct postings. The app intentionally avoids fuzzy title-only merging. CSV records are append-only snapshots. These records can keep a mirrored job visible after a live source drops it.

## Failure handling

| Condition | Result |
| --- | --- |
| Timeout, transport error, HTTP 408, 429 or selected 5xx | Up to three attempts with jitter or Retry-After. Delays above ten seconds defer the board to a later run. |
| Permanent HTTP error or redirect | Board fails without following redirects. |
| Invalid JSON, invalid root, response over 24 MiB or failed later page | Skip the board and retain the previous snapshot. |
| Malformed rows, overlapping pages, unexpected total or page cap | Record a partial sync. Keep valid jobs and skip retirement. |
| Overlapping CLI and API sync | A database lease prevents concurrent runs. A crashed worker's lease expires after 15 minutes. |
| Two tabs edit the same application | The second stale revision returns 409. Its notes remain in the dialog for copying. |
| Invalid CSV | Reject structural errors. Preview row problems with source line numbers. Limit the UI to 2 MB and the parser to 2,000 data rows. |
| Invalid or future date | Leave publication unverified. Date-only and timezone-naive values do not enter hourly filters. |

Lever uses pages of 100 with a 50-page cap. Fetches have a 60-second per-board budget including retries. The request does not launch a persistent worker. Large feeds, local disk contention and network latency can delay results. A process interrupted between boards can leave earlier boards committed. Replaying a sync reconciles them separately.

## Scheduling and inbox semantics

The FastAPI lifespan starts a task that checks SQLite every 30 seconds. A disabled schedule makes no outbound requests. When a refresh is due, a writer transaction advances the next run once across workers. The normal sync lease excludes competing writers. The scheduler skips missed intervals and records the last outcome. A crash after a claim can defer the refresh until the following interval. A manual sync is always possible after lease expiry.

Board links are parsed into provider and slug before storage. Only the supported API URL templates are fetched. Duplicate slugs and links collapse into one request per board per page. Pasted job URLs in manual entries are never requested by the server.

Each saved search has an independent last-reviewed job ID. Creation and filter changes start at the current maximum ID. The inbox applies the saved filters to later IDs up to a fixed upper bound. Marking a group reviewed advances its cursor through that bound, so newer arrivals remain unread. This is a filtered view. An edited or reopened older job does not generate a fresh alert, and time-sensitive filters can hide unread matches. Existing searches from before this feature default to a cursor of zero.

Calendar exports use all-day dates, stable per-job identifiers, revisions, escaped text and UTF-8 line folding. Titles and company names remain visible. Notes are omitted.

## Scoring

The score orders results. It is neither a probability of selection nor a match percentage.

| Component | Points |
| --- | --- |
| Experience | Entry-level +45, review +15, experienced -30, non-full-time -50 |
| Publication | Last hour +35, last 24 hours +25, last seven days +13, older or unverified 0 |
| Relevance | Up to 20 for the matched fraction of search terms or profile skills. With no keywords, a recognized job category gets 10. |

For example, an entry-level role published five hours ago with three of four profile skills scores 45 + 25 + 15 = 85. The date filter can separately enforce first publication. Role labels use text patterns, which can misread experience preferences, negation, abbreviations or multiple requirements. Graduation year, authorization to work, remote geography and degree eligibility require review.

## API surface

| Endpoint | Purpose |
| --- | --- |
| GET /api/health | Check database access |
| GET or PUT /api/preferences | Load or save skills, board IDs and refresh interval in minutes |
| POST /api/skills | Extract local skill suggestions from pasted text |
| POST /api/sync | Refresh up to twenty boards |
| GET /api/runs | View the last fifty non-demo reports |
| POST /api/capture | Add a single listing or return an existing job ID |
| GET /api/inbox | Preview three matches per saved search, or page by name and offset, plus due follow-ups |
| POST /api/inbox/read | Mark a search reviewed using its name and the returned through value |
| GET /api/calendar.ics | Download open follow-ups for live or demo mode |
| POST /api/import | Preview a CSV or append valid new records with commit=true |
| POST /api/demo | Seed isolated fictional records once |
| POST or DELETE /api/searches | Save named filters or remove a saved search |
| GET /api/jobs | Search, sort, paginate and summarize |
| GET /api/jobs/{id} | Full listing and last hundred activity records |
| PATCH /api/jobs/{id} | Update status and notes with revision, optionally change follow_up |
| GET /api/export | Export all matches with the same filters |

## Scale and trade-offs

SQLite WAL allows readers during writes. SQL narrows candidates by mode, status, source, experience and other exact fields. Python evaluates keyword overlap, skill counts and scoring across the candidates before sorting and slicing. Cost grows with the candidates and description length. The synthetic benchmark uses short descriptions. Re-evaluate on realistic payloads before adopting a larger deployment. Full-text indexes, precomputed skills and a separate worker are reasonable next steps for larger installations.

The local-only design avoids a hosted identity system. Host validation, same-origin write checks, untrusted content rendered as text, limited provider URLs and spreadsheet formula escaping reduce common risks. They do not provide accounts, authorization, database encryption or protection against malicious local software.
