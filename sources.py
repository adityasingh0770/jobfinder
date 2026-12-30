"""Isolated public-feed clients with bounded retries, pagination and validation."""
import asyncio
from email.utils import parsedate_to_datetime
import json
import random
import re
from urllib.parse import urlsplit
import httpx
from models import build_job, now

PROVIDERS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{slug}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{slug}",
}
MAX_BYTES = 24 * 1024 * 1024
PAGE_SIZE = 100
MAX_PAGES = 50


BOARD_HOSTS = {
    "boards.greenhouse.io": "greenhouse",
    "job-boards.greenhouse.io": "greenhouse",
    "jobs.lever.co": "lever",
    "jobs.ashbyhq.com": "ashby",
}


def canonical_boards(boards):
    """Extract only provider and slug. Never request or persist the pasted URL."""
    unique = {}
    for index, spec in enumerate(boards, 1):
        try:
            spec = spec.strip()
            if spec.lower().startswith("https://"):
                parts = urlsplit(spec)
                provider = BOARD_HOSTS[parts.netloc.lower()]
                slug = parts.path.split("/")[1]
                if provider == "greenhouse" and slug == "embed":
                    raise ValueError("Embedded board")
                spec = f"{provider}:{slug}"
            validate_board(spec)
        except (KeyError, IndexError, ValueError):
            raise ValueError(f"Board {index} needs a provider:company ID or a supported HTTPS board link.") from None
        unique[spec] = None
    return list(unique)


def validate_board(spec):
    provider, _, slug = spec.partition(":")
    if provider not in PROVIDERS or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", slug):
        raise ValueError("Expected a supported provider and board slug")
    return provider, slug


def convert(provider, slug, item):
    common = dict(source=provider, board=slug, company=slug)
    if provider == "greenhouse":
        first = item.get("first_published")
        common["company"] = item.get("company_name") or slug
        return build_job(**common, external_id=item["id"], title=item["title"],
                         location=(item.get("location") or {}).get("name"), description=item.get("content"),
                         apply_url=item["absolute_url"], published=first or item.get("updated_at"),
                         date_kind="first published" if first else "updated")
    if provider == "lever":
        cats = item.get("categories") or {}
        loc = cats.get("allLocations") or [cats.get("location") or ""]
        if not isinstance(loc, list):
            raise ValueError("Invalid locations")
        sections = [item.get("descriptionPlain") or item.get("description")]
        sections.extend(section.get("content") for section in item.get("lists") or [])
        sections.append(item.get("additionalPlain") or item.get("additional"))
        return build_job(**common, external_id=item["id"], title=item["text"],
                         location=", ".join(loc), description=" ".join(filter(None, sections)),
                         employment=cats.get("commitment") or "", workplace=item.get("workplaceType"),
                         apply_url=item.get("applyUrl") or item["hostedUrl"],
                         published=item.get("createdAt"), date_kind="reported created")
    locations = [item.get("location")] + [x.get("location") for x in item.get("secondaryLocations") or []]
    return build_job(**common, external_id=item.get("id") or item["jobUrl"], title=item["title"],
                     location=", ".join(filter(None, locations)), workplace=item.get("workplaceType"),
                     description=item.get("descriptionPlain") or item.get("descriptionHtml"),
                     employment=item.get("employmentType") or "", apply_url=item.get("applyUrl") or item["jobUrl"],
                     published=item.get("publishedAt"), date_kind="last published")


def parse(provider, slug, payload):
    raw = payload if provider == "lever" else payload["jobs"]
    if not isinstance(raw, list):
        raise ValueError("Expected a list of jobs")
    jobs, skipped = [], 0
    for item in raw:
        try:
            if provider == "ashby" and item.get("isListed") is False:
                continue
            jobs.append(convert(provider, slug, item))
        except (KeyError, ValueError, TypeError, AttributeError, AssertionError):
            skipped += 1
    return jobs, skipped


def backoff(header, attempt):
    if not header:
        return 2**attempt + random.uniform(0, 0.5)
    try:
        return int(header) if header.isdecimal() else max(0, (parsedate_to_datetime(header)-now()).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return 60


async def fetch(client, url, stats, sleep):
    for attempt in range(3):
        stats["requests"] += 1
        try:
            async with client.stream("GET", url, follow_redirects=False) as response:
                if response.status_code not in {408, 429, 500, 502, 503, 504} or attempt == 2:
                    response.raise_for_status()
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > MAX_BYTES:
                            raise ValueError("Response exceeded size limit")
                        body.extend(chunk)
                    return json.loads(body)
                delay = backoff(response.headers.get("Retry-After"), attempt)
                if delay > 10:
                    response.raise_for_status()
        except httpx.TransportError:
            if attempt == 2:
                raise
            delay = backoff(None, attempt)
        await sleep(max(0.2, delay))


async def read_board(spec, client, stats, sleep):
    provider, slug = validate_board(spec)
    url = PROVIDERS[provider].format(slug=slug)
    ids = set()
    for page in range(MAX_PAGES):
        target = url if provider != "lever" else f"{url}&skip={page*PAGE_SIZE}&limit={PAGE_SIZE}"
        data = await fetch(client, target, stats, sleep)
        jobs, dropped = parse(provider, slug, data)
        stats["skipped"] += dropped
        for job in jobs:
            if job.external_id in ids:
                stats["skipped"] += 1
                continue
            ids.add(job.external_id)
            stats["jobs"].append(job)
        if provider != "lever":
            total = (data.get("meta") or {}).get("total")
            if total is not None and total != len(data["jobs"]):
                stats["warning"] = "Reported total differs from received count"
            return
        if len(data) < PAGE_SIZE:
            return
        if stats["skipped"]:
            stats["warning"] = "Incomplete or overlapping page"
            return
    stats["warning"] = "Page cap reached"


async def collect(boards, client=None, sleep=asyncio.sleep):
    owned = client is None
    client = client or httpx.AsyncClient(timeout=httpx.Timeout(15, connect=5),
                                        headers={"User-Agent": "JobFinder/3.0 (public ATS feeds)"})
    gate = asyncio.Semaphore(4)

    async def get(spec):
        stats = {"board": spec, "jobs": [], "skipped": 0, "error": "", "warning": "", "requests": 0}
        async with gate:
            try:
                await asyncio.wait_for(read_board(spec, client, stats, sleep), timeout=60)
            except httpx.HTTPStatusError as exc:
                stats["error"] = f"HTTP {exc.response.status_code} on {spec}"
            except (TimeoutError, httpx.TimeoutException):
                stats["error"] = "Board timed out"
            except httpx.TransportError:
                stats["error"] = "Connection failed"
            except (KeyError, ValueError, TypeError, AttributeError, RecursionError, httpx.DecodingError):
                stats["error"] = "Malformed, oversized or unsupported feed"
        if stats["error"]:
            stats["jobs"].clear()
        return stats

    try:
        return await asyncio.gather(*(get(b) for b in sorted(set(boards))))
    finally:
        if owned:
            await client.aclose()
