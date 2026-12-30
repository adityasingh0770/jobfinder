"""Fictional examples for a safe, reproducible offline demonstration."""
from datetime import timedelta
from models import build_job, now, iso

def examples():
    records = [
      ("NovaForge (demo)", "Junior Backend Engineer", "Mumbai, India", "0–2 years. Python, FastAPI, PostgreSQL and Docker.", 0.3),
      ("BrightLabs (demo)", "Graduate ML Engineer", "Bengaluru, India", "Fresh graduates welcome. Python, PyTorch, machine learning.", 5),
      ("MetricWorks (demo)", "Data Analyst - Entry Level", "Remote (India)", "SQL, Excel and dashboards. Recruiting contact: careers@example.org.", 19),
      ("Northline (demo)", "Associate Software Developer", "Pune, India", "TypeScript, React and REST APIs; new graduates welcome.", 42),
      ("MetricWorks (demo)", "Data Scientist", "Hyderabad, India", "Python, statistics and experimentation.", 80),
      ("NovaForge (demo)", "Senior Platform Engineer", "Mumbai, India", "5+ years experience, Kubernetes.", 1),
      ("BrightLabs (demo)", "AI Research Intern", "Remote", "LLM evaluation, research internship.", 2),
      ("Northline (demo)", "Full Stack Developer", "Delhi, India", "React and SQL. Experience not specified.", None),
    ]
    return [build_job(source="demo", board="examples", external_id=i, company=c,title=t,
        location=l, description=d, employment="Intern" if "Intern" in t else "FullTime",
        apply_url=f"https://example.org/demo-jobs/{i}", published=iso(now()-timedelta(hours=h)) if h is not None else None,
        date_kind="first published", sample=True) for i,(c,t,l,d,h) in enumerate(records,1)]
