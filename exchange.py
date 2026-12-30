"""Local CSV import and export. Never import private notes as listing metadata."""
import csv
import io
from models import build_job, normalize_link

FIELDS = ("company", "title", "category", "location", "workplace", "eligibility", "eligibility_reason",
          "employment", "date_at", "date_kind", "recency", "score", "matches", "missing", "apply_url",
          "email", "email_evidence", "source", "board", "status", "notes", "follow_up", "active", "sample")


def cell(value):
    if isinstance(value, list):
        value = ", ".join(value)
    if isinstance(value, str) and value.lstrip(" \t\r\n\ufeff\u200b\xa0").startswith(("=", "+", "-", "@")):
        return "'"+value
    return value


def export_csv(rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(FIELDS)
    yield "\ufeff"+output.getvalue()
    for row in rows:
        output.seek(0)
        output.truncate()
        writer.writerow([cell(row[k]) for k in FIELDS])
        yield output.getvalue()


def parse_csv(data):
    # Find the first recognizable header within a short title/preamble.
    reader = csv.reader(io.StringIO(data.lstrip("\ufeff"), newline=""), strict=True)
    aliases = {"role": "title", "direct apply / role link": "apply_url", "location / work mode": "location",
               "experience / eligibility": "description", "url": "apply_url"}
    for i, cells in enumerate(reader):
        header = [aliases.get(c.strip().lower(), c.strip().lower()) for c in cells]
        if {"title", "company", "apply_url"} <= set(header):
            break
        if i >= 4:
            raise ValueError("Missing company, title and apply_url header")
    else:
        raise ValueError("No importable CSV header")
    if len(set(filter(bool, header))) != len(list(filter(bool, header))):
        raise ValueError("Duplicate column names")
    good, issues, known = [], [], set()
    for cells in reader:
        if not any(c.strip() for c in cells):
            continue
        if len(good)+len(issues) >= 2000:
            raise ValueError("Split imports into batches of at most 2,000 rows")
        raw = dict(zip(header, cells))
        try:
            if len(cells) != len(header):
                raise ValueError("Column count differs from header")
            if raw.get("sample", "").lower() in {"1", "true"}:
                raise ValueError("Demo row")
            link = raw["apply_url"].strip()
            key = normalize_link(link)
            if key in known:
                raise ValueError("Duplicate link in file")
            item = build_job(source="csv", board="local", external_id=key, company=raw["company"],
                             title=raw["title"], location=raw.get("location"), description=raw.get("description"),
                             employment=raw.get("employment", ""), apply_url=link, workplace=raw.get("workplace", ""))
            known.add(key)
            good.append(item)
        except (KeyError, ValueError, TypeError, AssertionError) as exc:
            issues.append({"line": reader.line_num, "issue": str(exc)})
    return good, issues
