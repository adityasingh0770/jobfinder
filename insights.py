"""Local, deterministic skill extraction. Count each skill at most once per job."""
from collections import Counter
import re

SKILLS = {
    "Python": ["python"], "JavaScript": ["javascript", "js"], "TypeScript": ["typescript"],
    "C++": ["c++"], "C#": ["c#"], "Java": ["java"], "Go": ["golang", "go programming", "go language"],
    "Rust": ["rust"], "Kotlin": ["kotlin"], "Swift": ["swift"], "HTML": ["html", "html5"],
    "CSS": ["css", "css3"], "React": ["react", "react.js", "reactjs"], "Next.js": ["next.js", "nextjs"],
    "Angular": ["angular"], "Vue": ["vue", "vue.js"], "Node.js": ["node.js","nodejs"], "Spring": ["spring boot"],
    "Django": ["django"], "FastAPI": ["fastapi"], "Flask": ["flask"], "REST": ["rest api", "rest apis", "restful"],
    "GraphQL": ["graphql"], "SQL": ["sql"], "PostgreSQL": ["postgresql", "postgres"], "MySQL": ["mysql"],
    "MongoDB": ["mongodb"], "Redis": ["redis"], "Kafka": ["kafka"], "Docker": ["docker"],
    "Kubernetes": ["kubernetes", "k8s"], "Git": ["git"], "CI/CD": ["ci/cd","continuous integration"],
    "Linux": ["linux"], "AWS": ["aws", "amazon web services"], "Azure": ["azure"],
    "GCP": ["gcp", "google cloud"], "Terraform": ["terraform"], "Spark": ["spark", "pyspark"],
    "Airflow": ["airflow"], "Excel": ["excel"], "Tableau": ["tableau"], "Power BI": ["power bi", "powerbi"],
    "Pandas": ["pandas"], "NumPy": ["numpy"], "PyTorch": ["pytorch"], "TensorFlow": ["tensorflow"],
    "scikit-learn": ["scikit-learn","sklearn"], "ML": ["ml","machine learning"],
    "NLP": ["nlp", "natural language processing"], "LLMs": ["llms", "llm", "large language models"],
    "RAG": ["rag", "retrieval augmented generation"], "LangChain": ["langchain"],
    "Testing": ["unit testing", "unit tests", "pytest", "integration testing"],
}
ALIASES = {alias: name for name, variants in SKILLS.items() for alias in variants}
PATTERN = re.compile(r"(?<![\w+#])(?:"+"|".join(map(re.escape, sorted(ALIASES, key=len, reverse=True)))+r")(?![\w+#])")


def extract(text):
    return {ALIASES[m.group()] for m in PATTERN.finditer(text.casefold())}


def summarize(rows, profile):
    owned = extract(profile)
    counts = Counter(skill for row in rows for skill in row["signals"])
    return [{"skill": s, "jobs": n, "listed": s in owned}
            for s, n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))[:15]]
