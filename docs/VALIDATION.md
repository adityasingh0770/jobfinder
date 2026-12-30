# Validation record

## Local run

- 60 automated Python tests passed on Python 3.12. The suite uses a mock HTTP transport, eight fictional demo roles and isolated SQLite databases.
- An actual local Uvicorn process served the HTML, JavaScript, CSS, OpenAPI schema and health endpoint. A loopback HTTP client seeded the demo, filtered Python roles, changed one application and verified the exported note.
- JavaScript syntax passed Node's checker. Chromium and Docker are separate CI jobs. They were unavailable for this local run. Live employer feeds were not exercised.

## Synthetic replay benchmark

Run `python benchmark.py --rows 10000`. In one local run, 10,000 short synthetic records loaded in 446 ms. Replaying them took 292 ms and added zero duplicate jobs. An entry-level filter with Python or SQL returned 3,750 matches. The median of five searches was 96.6 ms. These are local timings for generated fixtures. They exclude HTTP traffic, browser rendering and external API processing.

## Manual live check

1. Start the server and choose a current public employer slug. Confirm the success or failure report in Sync history.
2. Compare a few roles with their employer pages. Check location, source timestamps and the actual apply link.
3. Mark a listing Saved, refresh the same board and confirm the note persists. Export the filtered results and verify that the expected links are present.
4. For failed boards check the reported status, slug, public availability and network connectivity before retrying. Avoid polling a rate-limited service.
