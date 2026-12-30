# Validation record

## Local run

- 75 automated Python tests passed on Python 3.12. The suite uses a mock HTTP transport, eight fictional demo roles and isolated SQLite databases.
- An actual local Uvicorn process served the HTML, JavaScript, CSS, OpenAPI schema and health endpoint. A loopback HTTP client seeded the demo, filtered Python roles, changed one application and verified the exported note.
- JavaScript syntax passed Node's checker. The scheduled workflow test advances a simulated clock, ingests a mocked listing, checks its inbox match, saves an application and verifies the calendar event.

## GitHub Actions

- [CI run](https://github.com/adityasingh0770/jobfinder/actions/runs/52832550685) passed the initial 72-test workflow suite on Python 3.11, 3.12 and 3.13, a Chromium walkthrough and a Docker health check. Three further tests cover board link normalization, rejected inputs and request deduplication.
- [Public feed run](https://github.com/adityasingh0770/jobfinder/actions/runs/52832550497) on 31 December 2026 IST imported 197 Greenhouse listings from Airbnb, 39 Lever listings from Hevo Data and 15 Ashby listings from Secfix. All 251 were distinct in that snapshot. Counts change over time. The test checks ingestion and link format, without applying or verifying that individual vacancies remain open.
- Run `python -m tests.live_feeds` or select **Public feed integration** in Actions. The test tries a second company if a provider returns no complete, nonempty result. Network failures or a retired public board can affect this check independently of offline CI.

## Synthetic replay benchmark

Run `python benchmark.py --rows 10000`. In one local run, 10,000 short synthetic records loaded in 444 ms. Replaying them took 276 ms and added zero duplicate jobs. An entry-level filter with Python or SQL returned 3,750 matches. The median of five searches was 99.0 ms. These are local timings for generated fixtures. They exclude HTTP traffic, browser rendering and external API processing.

## Manual live check

1. Start the server and choose a current public employer slug. Confirm the success or failure report in Sync history.
2. Compare a few roles with their employer pages. Check location, source timestamps and the actual apply link.
3. Mark a listing Saved, refresh the same board and confirm the note persists. Export the filtered results and verify that the expected links are present.
4. For failed boards check the reported status, slug, public availability and network connectivity before retrying. Avoid polling a rate-limited service.
