"""Pure normalization and ranking functions shared by import, search and export."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
from ipaddress import ip_address
from insights import extract
import math
import re
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

UTC = timezone.utc


def now():
    return datetime.now(UTC)


def iso(dt):
    return dt.astimezone(UTC).isoformat(timespec="seconds") if dt else None


def date(value):
    """Only timezone-aware times or plausible Unix epochs qualify for hourly queries."""
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            v = float(value)
            if not math.isfinite(v) or v <= 0 or v >= 1e18:
                return None
            while v > 100_000_000_000:
                v /= 1000
            dt = datetime.fromtimestamp(v, UTC)
        else:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if not dt.tzinfo:
                return None
            dt = dt.astimezone(UTC)
        return dt if 2000 <= dt.year and dt <= now() else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None


class TextParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        if tag in {"p", "li", "br", "div", "h1", "h2", "h3"}:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        if tag in {"p", "li", "div"}:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def plain(html):
    parser = TextParser()
    parser.feed(unescape((html or "")[:150000]))
    parser.close()
    return " ".join("".join(parser.parts).split())[:35000]


def normalize_link(value):
    if not isinstance(value, str) or len(value) > 4096 or re.search(r'[\s\x00-\x1f\\]', value):
        raise ValueError("Malformed application link")
    parts = urlsplit(value)
    host = parts.hostname or ""
    if (parts.scheme not in ("https", "http") or "@" in parts.netloc or
            "." not in host or host.endswith((".local", ".localhost")) or
            parts.port not in (None, 80, 443)):
        raise ValueError("Expected a public web link")
    try:
        addr = ip_address(host)
    except ValueError:
        if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,63}", host, re.I):
            raise ValueError("Invalid domain")
    else:
        if not addr.is_global:
            raise ValueError("Local address")
    # Keep role IDs in query strings and SPA fragments. Never fetch these URLs server-side.
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not (k.lower().startswith("utm_") or k.lower() in {"gh_src", "lever-source"})]
    fragment = "" if parts.fragment.lower() == "apply" else parts.fragment
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path.rstrip("/") or "/",
                       urlencode(sorted(query)), fragment))


ROLE_PATTERNS = {
    "AI / ML": r"\b(ai|ml|machine learning|artificial intelligence|nlp|computer vision|mlops|llm)\b",
    "Data": r"\b(data (analyst|scientist|engineer|science|analytics)|business analyst|analytics engineer|bi analyst)\b",
    "Software": r"\b(software|full[- ]?stack|front[- ]?end|back[- ]?end|developer|sde|devops|qa engineer|site reliability|platform engineer|mobile engineer|swe)\b",
}


def category(title):
    return next((k for k, p in ROLE_PATTERNS.items() if re.search(p, title, re.I)), "Other")


YEARS = re.compile(r"\b(\d{1,2})\s*(?:[-–—]|to)?\s*(?:\d{1,2})?\s*\+?\s*(?:years?|yrs?)\b"
                   r"(?:\s+of)?(?:\s+(?:professional|relevant|work|industry|software|engineering|prior|practical)){0,3}\s+experience\b", re.I)


def eligibility(title, body, employment):
    t = title.lower()
    mode = re.sub(r"[^a-z]", "", employment.lower())
    if re.search(r"\b(intern|internship|part[- ]time|contract|temporary|apprentice)\b", t) or mode in {
            "intern", "internship", "parttime", "contract", "contractor", "temporary"}:
        return "Not full-time", "Internship, part-time or contract signal"
    if re.search(r"\b(senior|sr|staff|principal|lead|manager|director|head of|engineer iii)\b", t):
        return "Experienced", "Senior title signal"
    requirements = list(YEARS.finditer(title + " " + body))
    if requirements:
        top = max(requirements, key=lambda m: int(m[1]))
        n = int(top[1])
        if n >= 3:
            level = "Review" if re.search(r"preferred|nice to have|optional", (title+" "+body)[top.start():top.end()+25], re.I) else "Experienced"
            return level, "Check requirement: " + top[0]
        if n >= 1:
            return "Review", "Prior experience may be required: " + top[0]
        return "Entry-level", "Experience range includes zero: " + top[0]
    if re.search(r"\b(new grad(?:uate)?|graduate (program|engineer|trainee)|freshers?|entry[- ]level|junior|engineer i|sde i|trainee)\b", t):
        return "Entry-level", "Junior or graduate title"
    if re.search(r"\b(fresh graduates?|new graduates?|new grads?|no (?:prior )?experience required)\b", body, re.I):
        return "Entry-level", "Graduate or no-experience language in description"
    return "Review", "No explicit entry-level requirement found"


CONTACT = re.compile(r"(?<![\w.+-])(?:hr|careers?|jobs?|recruit(?:ing|ment)?|talent(?:acquisition)?|hiring)"
                     r"(?:[._+-][\w.-]+)?@[a-z0-9.-]+\.[a-z]{2,}", re.I)


def contact(body):
    if re.search(r"no (?:unsolicited )?(?:emails?|outreach)|do not (?:email|contact)|not accept .{0,24}email", body, re.I):
        return "", ""
    candidates = []
    for match in CONTACT.finditer(body):
        context = body[max(0, match.start()-110):match.end()+90]
        if re.search(r"accommodation|accessibility|fraud|phishing|disability|privacy request", context, re.I):
            continue
        address = match[0].lower()
        if ".." not in address:
            candidates.append((0 if address.startswith("hr@") else 1, match.start(), address, context))
    return min(candidates)[2:] if candidates else ("", "")


@dataclass(frozen=True)
class Job:
    source: str
    board: str
    external_id: str
    company: str
    title: str
    location: str
    description: str
    employment: str
    apply_url: str
    date_at: str | None
    date_kind: str
    category: str
    eligibility: str
    eligibility_reason: str
    email: str
    email_evidence: str
    sample: bool = False
    original_url: str = ""
    workplace: str = "Unknown"

    def as_dict(self):
        return asdict(self)


def build_job(*, source, board, external_id, company, title, location="", description="",
              employment="", apply_url, published=None, date_kind="unknown", sample=False, workplace=""):
    if not isinstance(title, str) or not title.strip() or len(title) > 500:
        raise ValueError("Missing or malformed job title")
    if external_id is None or not str(external_id).strip() or len(str(external_id)) > 4096:
        raise ValueError("Missing or invalid source ID")
    if not all(isinstance(value, str) for value in (employment, company)):
        raise ValueError("Invalid employer or employment type")
    if not company.strip():
        raise ValueError("Missing employer")
    title = " ".join(title.split())
    description = plain(description)
    location = " ".join((location or "Not specified").split())[:1000]
    dt = date(published)
    elig, reason = eligibility(title, description, employment)
    email, evidence = contact(description)
    signal = workplace if workplace and workplace.lower() not in ("unspecified", "unknown") else location+" "+title
    work = next((name for name in ("Hybrid", "Remote", "Onsite")
                 if re.search(r"\b"+name+r"\b", re.sub(r"on[- ]site", "onsite", signal, flags=re.I), re.I)), "Unknown")
    return Job(source, board, str(external_id), company.strip()[:250], title, location, description,
               employment or "Not specified", normalize_link(apply_url), iso(dt), date_kind if dt else "unknown",
               category(title), elig, reason, email, evidence, sample, apply_url, work)


def recency(job, at=None):
    d = date(job.get("date_at"))
    if not d or job.get("date_kind") not in {"first published", "last published"}:
        return "unknown"
    age = ((at or now()) - d).total_seconds()
    if age < 0:
        return "unknown"
    return "1h" if age <= 3600 else "24h" if age <= 86400 else "7d" if age <= 604800 else "older"


def terms(text):
    return sorted(set(re.findall(r"\.?[a-z0-9]+(?:[.][a-z0-9]+)*(?:\+\+|#)?", text.lower())))


def explain(job, keywords="", at=None, profile=False):
    level = {"Entry-level": 45, "Review": 15, "Experienced": -30, "Not full-time": -50}[job["eligibility"]]
    fresh = {"1h": 35, "24h": 25, "7d": 13, "older": 0, "unknown": 0}[recency(job, at)]
    wanted = set(terms(keywords))
    available = set(terms(" ".join([job["title"], job["company"], job["description"]]))) if wanted else set()
    if profile:
        # Resolve aliases and multiword skill names as units, retaining free-form terms.
        wanted = {item.strip().casefold() for item in keywords.split(",") if item.strip()}
        available = {skill.casefold() for skill in job["signals"]}
        contents = " ".join([job["title"], job["description"]]).casefold()
        available |= {value for value in wanted if (extract(value) & set(job["signals"])) or
                      re.search(r"(?<![\w+#])" + re.escape(value) + r"(?![\w+#])", contents)}
    matched = sorted(wanted & available)
    fit = round(20 * len(matched) / len(wanted)) if wanted else (10 if job["category"] != "Other" else 0)
    return {"score": level + fresh + fit, "matches": matched, "missing": sorted(wanted-available),
            "breakdown": {"experience": level, "publication": fresh, "relevance": fit}}


def score(job, keywords="", at=None):
    result = explain(job, keywords, at)
    return result["score"], result["matches"]
