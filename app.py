"""
Resume Analyzer - AI-Based Resume Ranking, Candidate & Filtering Platform
=========================================================================
Single-file Flask backend supporting:
  - AWS Mode: Amazon DynamoDB (3 tables) + Amazon SNS via Boto3 using
              the default credential provider chain (IAM Role / EC2 Instance Profile).
  - Local Demo Mode: Persistent JSON storage (instance/demo_data.json) with
              realistic sample data and simulated Amazon SNS notification logging.

No AWS access keys or secret keys are ever hardcoded or requested.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import math
import os
import re
import tempfile
import threading
import uuid
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    render_template,
    request,
)
from markupsafe import escape
from werkzeug.utils import secure_filename

# Optional dotenv support for non-secret configuration overrides
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

# Optional AWS SDK (mandatory in requirements.txt)
try:
    import boto3
    from botocore.config import Config as BotoConfig
    from botocore.exceptions import (
        BotoCoreError,
        ClientError,
        NoCredentialsError,
        PartialCredentialsError,
    )

    BOTO3_AVAILABLE = True
except ImportError:
    BOTO3_AVAILABLE = False
    boto3 = None  # type: ignore[assignment]
    BotoConfig = None  # type: ignore[assignment]
    BotoCoreError = ClientError = NoCredentialsError = PartialCredentialsError = Exception  # type: ignore[misc,assignment]

# Optional resume document parsers
try:
    from pypdf import PdfReader

    PYPDF_AVAILABLE = True
except ImportError:
    PYPDF_AVAILABLE = False
    PdfReader = None  # type: ignore[assignment]

try:
    import docx  # python-docx

    DOCX_AVAILABLE = True
except ImportError:
    DOCX_AVAILABLE = False
    docx = None  # type: ignore[assignment]


# =============================================================================
# Configuration & Constants
# =============================================================================

BASE_DIR = Path(__file__).resolve().parent
IS_SERVERLESS = bool(
    os.getenv("VERCEL") or os.getenv("VERCEL_ENV") or os.getenv("AWS_LAMBDA_FUNCTION_NAME")
)
INSTANCE_DIR = (
    Path(tempfile.gettempdir()) / "resume_analyzer_instance"
    if IS_SERVERLESS
    else (BASE_DIR / "instance")
)
INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
DEMO_DATA_FILE = INSTANCE_DIR / "demo_data.json"

ALLOWED_EXTENSIONS = {"pdf", "docx", "txt", "md"}
VALID_STATUSES = ["New", "Shortlisted", "Interview", "Offer", "Rejected"]
EDUCATION_LEVELS = ["None", "High School", "Associate", "Bachelor", "Master", "PhD"]
EDUCATION_RANK = {level: idx for idx, level in enumerate(EDUCATION_LEVELS)}

DEFAULT_WEIGHTS = {
    "skills": 40,
    "semantic": 25,
    "experience": 20,
    "education": 15,
}

# Non-secret environment configuration
APP_MODE_CONFIG = os.getenv("APP_MODE", "auto").strip().lower()
ALLOWED_ORIGINS = [
    o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()
]
AWS_REGION = os.getenv("AWS_REGION", os.getenv("AWS_DEFAULT_REGION", "ap-south-1")).strip()
DYNAMODB_TABLE = os.getenv("DYNAMODB_TABLE", "").strip()
DYNAMODB_JOBS_TABLE = os.getenv("DYNAMODB_JOBS_TABLE", "resume-analyzer-jobs").strip()
DYNAMODB_CANDIDATES_TABLE = os.getenv(
    "DYNAMODB_CANDIDATES_TABLE", "resume-analyzer-candidates"
).strip()
DYNAMODB_NOTIFICATIONS_TABLE = os.getenv(
    "DYNAMODB_NOTIFICATIONS_TABLE", "resume-analyzer-notifications"
).strip()
CANDIDATES_GSI_NAME = os.getenv("CANDIDATES_GSI_NAME", "CandidateIdIndex").strip()
SNS_TOPIC_ARN = os.getenv("SNS_TOPIC_ARN", "").strip()
S3_BUCKET_NAME = os.getenv("S3_BUCKET_NAME", "").strip()
HIGH_MATCH_THRESHOLD_DEFAULT = max(0, min(100, int(os.getenv("HIGH_MATCH_THRESHOLD", "78"))))
MAX_UPLOAD_MB = max(1, min(25, int(os.getenv("MAX_UPLOAD_MB", "10"))))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
logger = logging.getLogger("resume_analyzer")


# =============================================================================
# Utility Helpers
# =============================================================================


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def to_decimal(value: Any) -> Any:
    """Recursively convert Python ints/floats into DynamoDB-compatible Decimals."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return Decimal("0")
        return Decimal(str(round(value, 2)))
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, list):
        return [to_decimal(v) for v in value]
    if isinstance(value, dict):
        return {str(k): to_decimal(v) for k, v in value.items()}
    return value


def from_decimal(value: Any) -> Any:
    """Recursively convert DynamoDB Decimals back into standard Python ints/floats."""
    if isinstance(value, Decimal):
        if value % 1 == 0:
            return int(value)
        return float(value)
    if isinstance(value, list):
        return [from_decimal(v) for v in value]
    if isinstance(value, dict):
        return {str(k): from_decimal(v) for k, v in value.items()}
    return value


def clamp(val: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, val))


def safe_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return default


def normalize_skill_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = [s.strip() for s in re.split(r"[,;\n|]+", raw) if s.strip()]
    elif isinstance(raw, list):
        items = [str(s).strip() for s in raw if str(s).strip()]
    else:
        items = []
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        canonical = canonicalize_skill_name(item)
        key = canonical.lower()
        if key not in seen:
            seen.add(key)
            result.append(canonical)
    return result


# =============================================================================
# AI / NLP Skill Taxonomy & Resume Ranking Engine
# =============================================================================

# Canonical skill name -> list of lowercase aliases / abbreviations
SKILL_TAXONOMY: dict[str, list[str]] = {
    # Programming Languages
    "Python": ["python", "python3", "py"],
    "JavaScript": ["javascript", "js", "ecmascript", "es6"],
    "TypeScript": ["typescript", "ts"],
    "Java": ["java", "core java", "java 17", "java 11"],
    "C#": ["c#", "csharp", "c sharp"],
    "C++": ["c++", "cpp"],
    "Go": ["golang", "go lang"],
    "Rust": ["rust", "rustlang"],
    "Ruby": ["ruby"],
    "PHP": ["php"],
    "SQL": ["sql", "t-sql", "pl/sql"],
    "R": ["r programming", "r language", "rstudio"],
    "Scala": ["scala"],
    "Bash": ["bash", "shell scripting", "shell script"],
    # Backend & APIs
    "Flask": ["flask"],
    "Django": ["django", "django rest framework", "drf"],
    "FastAPI": ["fastapi", "fast api"],
    "Node.js": ["node.js", "nodejs", "node js"],
    "Express.js": ["express.js", "expressjs", "express"],
    "Spring Boot": ["spring boot", "springboot", "spring framework"],
    ".NET": [".net", "dotnet", "asp.net", "asp.net core"],
    "GraphQL": ["graphql", "apollo"],
    "REST APIs": ["rest api", "rest apis", "restful", "restful api", "openapi", "swagger"],
    "Microservices": ["microservices", "microservice architecture"],
    "gRPC": ["grpc"],
    "Celery": ["celery"],
    # Frontend
    "React": ["react", "react.js", "reactjs"],
    "Next.js": ["next.js", "nextjs"],
    "Vue.js": ["vue.js", "vuejs", "vue"],
    "Angular": ["angular", "angularjs"],
    "HTML5": ["html5", "html"],
    "CSS3": ["css3", "css"],
    "Tailwind CSS": ["tailwind", "tailwind css", "tailwindcss"],
    "Redux": ["redux", "redux toolkit"],
    "Webpack": ["webpack", "vite"],
    "Responsive Design": ["responsive design", "responsive ui", "mobile-first"],
    # Cloud & AWS
    "AWS": ["aws", "amazon web services"],
    "EC2": ["ec2", "amazon ec2"],
    "DynamoDB": ["dynamodb", "amazon dynamodb"],
    "S3": ["s3", "amazon s3"],
    "AWS Lambda": ["aws lambda", "lambda functions", "serverless lambda"],
    "SNS": ["sns", "amazon sns", "simple notification service"],
    "SQS": ["sqs", "amazon sqs"],
    "IAM": ["iam", "aws iam", "iam roles", "instance profile", "rbac"],
    "CloudFormation": ["cloudformation", "aws cdk", "cdk"],
    "ECS": ["ecs", "fargate", "amazon ecs"],
    "EKS": ["eks", "amazon eks"],
    "RDS": ["rds", "amazon rds", "aurora"],
    "CloudWatch": ["cloudwatch", "amazon cloudwatch"],
    "API Gateway": ["api gateway", "amazon api gateway"],
    "Boto3": ["boto3", "aws sdk"],
    "Azure": ["azure", "microsoft azure"],
    "GCP": ["gcp", "google cloud", "google cloud platform"],
    # DevOps & Infra
    "Docker": ["docker", "containerization", "containers"],
    "Kubernetes": ["kubernetes", "k8s", "helm"],
    "Terraform": ["terraform", "iac", "infrastructure as code"],
    "CI/CD": ["ci/cd", "cicd", "continuous integration", "continuous delivery"],
    "GitHub Actions": ["github actions"],
    "Jenkins": ["jenkins"],
    "GitLab CI": ["gitlab ci", "gitlab ci/cd"],
    "Git": ["git", "github", "gitlab", "bitbucket"],
    "Linux": ["linux", "ubuntu", "amazon linux", "centos", "unix"],
    "Nginx": ["nginx", "apache"],
    "Prometheus": ["prometheus"],
    "Grafana": ["grafana"],
    "Ansible": ["ansible"],
    # Databases
    "PostgreSQL": ["postgresql", "postgres", "psql"],
    "MySQL": ["mysql", "mariadb"],
    "MongoDB": ["mongodb", "mongo"],
    "Redis": ["redis"],
    "Elasticsearch": ["elasticsearch", "opensearch"],
    "SQLite": ["sqlite"],
    "Snowflake": ["snowflake"],
    "BigQuery": ["bigquery", "big query"],
    "Redshift": ["redshift", "amazon redshift"],
    # AI / ML / Data Science
    "Machine Learning": ["machine learning", "ml", "supervised learning", "unsupervised learning"],
    "Deep Learning": ["deep learning", "neural networks", "cnn", "rnn", "transformers"],
    "NLP": ["nlp", "natural language processing", "text mining", "llms", "llm"],
    "PyTorch": ["pytorch"],
    "TensorFlow": ["tensorflow", "keras"],
    "Scikit-learn": ["scikit-learn", "sklearn"],
    "Pandas": ["pandas"],
    "NumPy": ["numpy"],
    "LangChain": ["langchain", "rag", "retrieval augmented generation"],
    "Hugging Face": ["hugging face", "huggingface"],
    "OpenAI API": ["openai", "openai api", "gpt"],
    "MLOps": ["mlops", "mlflow", "sagemaker", "model deployment"],
    "Computer Vision": ["computer vision", "opencv", "yolo"],
    "Apache Spark": ["apache spark", "pyspark", "spark"],
    "Airflow": ["airflow", "apache airflow"],
    "Kafka": ["kafka", "apache kafka"],
    "ETL": ["etl", "data pipeline", "data pipelines", "elt"],
    "Feature Engineering": ["feature engineering"],
    "Statistics": ["statistics", "statistical modeling", "a/b testing", "hypothesis testing"],
    # Analytics & BI
    "Power BI": ["power bi", "powerbi", "dax"],
    "Tableau": ["tableau"],
    "Looker": ["looker", "looker studio"],
    "Excel": ["excel", "microsoft excel", "pivot tables", "vlookup"],
    "Data Visualization": ["data visualization", "matplotlib", "seaborn", "plotly"],
    "Data Modeling": ["data modeling", "star schema", "data warehouse", "warehousing"],
    "dbt": ["dbt", "data build tool"],
    "DAX": ["dax"],
    # Testing & Security
    "Pytest": ["pytest", "unittest"],
    "Jest": ["jest", "vitest"],
    "Cypress": ["cypress", "playwright", "selenium"],
    "OAuth 2.0": ["oauth", "oauth2", "oauth 2.0", "jwt", "oidc"],
    "Cybersecurity": ["cybersecurity", "owasp", "penetration testing", "appsec", "soc2"],
    "Unit Testing": ["unit testing", "integration testing", "tdd", "automated testing"],
    # Product / Collaboration
    "Agile": ["agile", "scrum", "kanban", "jira"],
    "System Design": ["system design", "distributed systems", "architecture", "scalability"],
    "Stakeholder Management": ["stakeholder management", "cross-functional", "executive presentations"],
    "UI/UX": ["ui/ux", "figma", "wireframing", "accessibility", "wcag"],
    "Technical Writing": ["technical writing", "documentation", "rfc"],
}

ALIAS_TO_CANONICAL: dict[str, str] = {}
for _canonical, _aliases in SKILL_TAXONOMY.items():
    ALIAS_TO_CANONICAL[_canonical.lower()] = _canonical
    for _alias in _aliases:
        ALIAS_TO_CANONICAL[_alias.lower()] = _canonical

STOP_WORDS = {
    "a", "an", "the", "and", "or", "but", "if", "then", "else", "for", "of", "in", "on",
    "at", "to", "from", "by", "with", "as", "is", "are", "was", "were", "be", "been",
    "being", "have", "has", "had", "do", "does", "did", "will", "would", "shall", "should",
    "can", "could", "may", "might", "must", "this", "that", "these", "those", "it", "its",
    "we", "our", "you", "your", "they", "their", "them", "he", "she", "his", "her", "who",
    "what", "when", "where", "why", "how", "all", "any", "both", "each", "more", "most",
    "other", "some", "such", "no", "nor", "not", "only", "own", "same", "so", "than", "too",
    "very", "about", "into", "over", "after", "before", "between", "under", "through",
    "during", "using", "used", "use", "work", "worked", "working", "team", "teams", "role",
    "roles", "strong", "solid", "good", "great", "including", "across", "within", "ability",
    "skills", "skill", "experience", "experienced", "years", "year", "plus", "candidate",
    "responsibilities", "requirements", "preferred", "required", "job", "position", "company",
    "built", "build", "develop", "developed", "developing", "manage", "managed", "etc",
}

ACTION_VERBS = {
    "architected", "automated", "built", "created", "delivered", "deployed", "designed",
    "developed", "drove", "engineered", "established", "implemented", "improved", "increased",
    "launched", "led", "mentored", "migrated", "modeled", "optimized", "orchestrated",
    "reduced", "refactored", "scaled", "shipped", "spearheaded", "streamlined", "transformed",
    "validated", "accelerated", "achieved", "analyzed", "collaborated", "consolidated",
}

MONTH_MAP = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10,
    "nov": 11, "november": 11, "dec": 12, "december": 12,
}


def canonicalize_skill_name(skill: str) -> str:
    cleaned = skill.strip()
    if not cleaned:
        return ""
    return ALIAS_TO_CANONICAL.get(cleaned.lower(), cleaned)


def _skill_pattern(term: str) -> re.Pattern[str]:
    escaped = re.escape(term.lower())
    return re.compile(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", re.IGNORECASE)


def extract_skills_from_text(text: str, extra_skills: list[str] | None = None) -> list[str]:
    """Detect canonical technical and domain skills from resume text."""
    if not text:
        return []
    lower_text = text.lower()
    found: dict[str, str] = {}

    for canonical, aliases in SKILL_TAXONOMY.items():
        # Skip single-letter ambiguous aliases like "r" or "py" unless exact phrase matches
        candidates = [canonical.lower()] + aliases
        for term in candidates:
            if len(term) <= 2 and term not in {"go", "c#", "ai", "ml", "s3", "ts", "js"}:
                continue
            if term == "go":
                if re.search(r"\bgolang\b|\bgo\s+(?:programming|developer|engineer|services|microservices)\b", lower_text):
                    found[canonical.lower()] = canonical
                    break
                continue
            if term == "js":
                if re.search(r"(?<![a-z0-9\.])js(?![a-z0-9])", text):
                    found[canonical.lower()] = canonical
                    break
                continue
            if term == "ts":
                if re.search(r"(?<![a-z0-9\.])ts(?![a-z0-9])", text):
                    found[canonical.lower()] = canonical
                    break
                continue
            if _skill_pattern(term).search(lower_text):
                found[canonical.lower()] = canonical
                break

    if extra_skills:
        for custom in extra_skills:
            c = canonicalize_skill_name(custom)
            if not c or c.lower() in found:
                continue
            if _skill_pattern(custom).search(lower_text) or _skill_pattern(c).search(lower_text):
                found[c.lower()] = c

    return sorted(found.values(), key=lambda s: s.lower())


def simple_stem(word: str) -> str:
    if len(word) <= 3:
        return word
    for suffix in ("ation", "ition", "ment", "ness", "ing", "ers", "ied", "ies", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            if suffix == "ies":
                return word[:-3] + "y"
            return word[: -len(suffix)]
    return word


def tokenize_for_similarity(text: str) -> list[str]:
    tokens = re.findall(r"[a-zA-Z][a-zA-Z0-9\+#\.\-]{1,}", text.lower())
    result: list[str] = []
    for tok in tokens:
        tok = tok.strip(".-")
        if len(tok) < 2 or tok in STOP_WORDS:
            continue
        result.append(simple_stem(tok))
    return result


def compute_tfidf_cosine(doc_a: str, doc_b: str) -> float:
    """Compute TF-IDF cosine similarity (0-100 scale) with IDF weighting over the pair."""
    tokens_a = tokenize_for_similarity(doc_a)
    tokens_b = tokenize_for_similarity(doc_b)
    if not tokens_a or not tokens_b:
        return 0.0

    counts_a = Counter(tokens_a)
    counts_b = Counter(tokens_b)
    vocab = set(counts_a.keys()) | set(counts_b.keys())

    # Sublinear TF + smooth IDF + bigram bonus for domain phrase overlap
    len_a = sum(counts_a.values())
    len_b = sum(counts_b.values())
    vec_a: dict[str, float] = {}
    vec_b: dict[str, float] = {}
    for term in vocab:
        df = (1 if term in counts_a else 0) + (1 if term in counts_b else 0)
        idf = math.log((3.0) / (1.0 + df)) + 1.0
        if term in counts_a:
            vec_a[term] = (1.0 + math.log(counts_a[term])) * idf / math.sqrt(len_a)
        if term in counts_b:
            vec_b[term] = (1.0 + math.log(counts_b[term])) * idf / math.sqrt(len_b)

    dot = sum(vec_a[t] * vec_b[t] for t in vec_a if t in vec_b)
    mag_a = math.sqrt(sum(v * v for v in vec_a.values()))
    mag_b = math.sqrt(sum(v * v for v in vec_b.values()))
    cosine = (dot / (mag_a * mag_b)) if (mag_a > 0 and mag_b > 0) else 0.0

    # Job keyword coverage boost (recall of job terms inside resume)
    job_terms = set(counts_a.keys())
    resume_terms = set(counts_b.keys())
    coverage = len(job_terms & resume_terms) / max(1, len(job_terms))

    # Blend cosine similarity and keyword recall for calibrated 0-100 score
    raw_score = (cosine * 0.55 + coverage * 0.45) * 145.0
    return round(clamp(raw_score, 0.0, 100.0), 1)


def extract_years_experience(text: str) -> float:
    """Estimate total years of professional experience from explicit mentions and work date spans."""
    if not text:
        return 0.0
    current_year = datetime.now(timezone.utc).year
    current_month = datetime.now(timezone.utc).month

    explicit_years: list[float] = []
    for match in re.finditer(
        r"\b(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:professional\s+|industry\s+|relevant\s+|hands-on\s+|software\s+|engineering\s+|data\s+)?experience\b",
        text,
        re.IGNORECASE,
    ):
        yrs = float(match.group(1))
        if 0 < yrs <= 40:
            explicit_years.append(yrs)

    for match in re.finditer(r"\b(\d{1,2})\s*\+\s*(?:years?|yrs?)\b", text, re.IGNORECASE):
        yrs = float(match.group(1))
        if 0 < yrs <= 40:
            explicit_years.append(yrs)

    # Extract work date intervals line-by-line while skipping Education sections
    intervals: list[tuple[int, int]] = []
    month_pat = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    range_pat = re.compile(
        rf"(?:({month_pat})\s+)?(19\d{{2}}|20\d{{2}})\s*(?:-|–|—|to)\s*(?:(present|current|now|till\s+date)|(?:({month_pat})\s+)?(19\d{{2}}|20\d{{2}}))",
        re.IGNORECASE,
    )
    edu_section_pat = re.compile(r"^\s*(?:education|academic|qualifications)\s*:?\s*$", re.IGNORECASE)
    other_section_pat = re.compile(
        r"^\s*(?:experience|work\s+experience|employment|projects|skills|certifications|summary|professional\s+summary)\s*:?\s*$",
        re.IGNORECASE,
    )
    edu_line_pat = re.compile(
        r"\b(b\.?tech|b\.?s\.?c?|b\.?e\.?|m\.?tech|m\.?s\.?c?|m\.?b\.?a\.?|bachelor|master|university|college|institute|school|degree|gpa|ph\.?d\.?|diploma)\b",
        re.IGNORECASE,
    )

    in_education = False
    for line in text.splitlines():
        if edu_section_pat.match(line):
            in_education = True
            continue
        if other_section_pat.match(line):
            in_education = False
            continue
        if in_education or edu_line_pat.search(line):
            continue
        for m in range_pat.finditer(line):
            s_month_str, s_year_str, present_str, e_month_str, e_year_str = m.groups()
            s_year = int(s_year_str)
            if s_year < 1985 or s_year > current_year:
                continue
            s_month = MONTH_MAP.get((s_month_str or "jan").lower(), 1)
            if present_str:
                e_year, e_month = current_year, current_month
            else:
                e_year = int(e_year_str)
                if e_year < s_year or e_year > current_year + 1:
                    continue
                e_month = MONTH_MAP.get((e_month_str or "dec").lower(), 12)
            start_idx = s_year * 12 + s_month
            end_idx = e_year * 12 + e_month
            duration = end_idx - start_idx
            if 1 <= duration <= 300:
                intervals.append((start_idx, end_idx))

    merged_months = 0
    if intervals:
        intervals.sort()
        cur_start, cur_end = intervals[0]
        for s, e in intervals[1:]:
            if s <= cur_end:
                cur_end = max(cur_end, e)
            else:
                merged_months += cur_end - cur_start
                cur_start, cur_end = s, e
        merged_months += cur_end - cur_start

    span_years = round(merged_months / 12.0, 1)
    max_explicit = max(explicit_years) if explicit_years else 0.0
    # Use the stronger reliable signal
    return round(min(40.0, max(max_explicit, span_years)), 1)


def extract_education(text: str) -> str:
    if not text:
        return "None"
    patterns = [
        ("PhD", r"\b(ph\.?d\.?|doctorate|doctor of philosophy)\b"),
        ("Master", r"\b(m\.?s\.?c?|m\.?tech|m\.?eng|m\.?b\.?a\.?|master(?:'s|s)?\s+(?:of|in|degree)?|postgraduate|mscs)\b"),
        ("Bachelor", r"\b(b\.?s\.?c?|b\.?tech|b\.?e\.?|b\.?eng|bachelor(?:'s|s)?\s+(?:of|in|degree)?|undergraduate|bscs|bca)\b"),
        ("Associate", r"\b(associate(?:'s|s)?\s+(?:of|in|degree)?|diploma in)\b"),
        ("High School", r"\b(high school|ged|secondary school)\b"),
    ]
    for level, pat in patterns:
        if re.search(pat, text, re.IGNORECASE):
            return level
    return "None"


def extract_contact_info(text: str, filename: str = "") -> dict[str, str]:
    email_match = re.search(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", text)
    phone_match = re.search(r"(?:\+?\d{1,3}[\s.\-]?)?(?:\(?\d{3}\)?[\s.\-]?)\d{3}[\s.\-]?\d{4}", text)
    linkedin_match = re.search(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[A-Za-z0-9\-_%]+/?", text, re.IGNORECASE)
    github_match = re.search(r"(?:https?://)?(?:www\.)?github\.com/[A-Za-z0-9\-_]+/?", text, re.IGNORECASE)

    # Heuristic candidate name from first non-empty lines
    name = ""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for line in lines[:5]:
        if "@" in line or "http" in line.lower() or "resume" in line.lower() or "curriculum" in line.lower():
            continue
        cleaned = re.sub(r"[^A-Za-z\s'\-\.]", "", line).strip()
        words = cleaned.split()
        if 2 <= len(words) <= 4 and all(len(w) >= 2 for w in words) and len(cleaned) <= 42:
            name = " ".join(w.capitalize() if w.isupper() else w for w in words)
            break

    if not name and filename:
        stem = Path(filename).stem
        stem = re.sub(r"(?i)(resume|cv|final|updated|draft|\d+)", " ", stem)
        stem = re.sub(r"[_\-\.]+", " ", stem).strip()
        if stem:
            name = " ".join(w.capitalize() for w in stem.split()[:3])

    if not name:
        name = "Unnamed Candidate"

    # Optional location heuristic (City, ST / City, Country)
    location = ""
    loc_match = re.search(
        r"\b([A-Z][a-zA-Z]+(?:\s[A-Z][a-zA-Z]+)?,\s*(?:[A-Z]{2}|India|UK|Canada|Germany|Singapore|Remote|USA|United States))\b",
        text[:600],
    )
    if loc_match:
        location = loc_match.group(1)

    return {
        "name": name,
        "email": email_match.group(0) if email_match else "",
        "phone": phone_match.group(0).strip() if phone_match else "",
        "linkedin": (
            linkedin_match.group(0)
            if linkedin_match and linkedin_match.group(0).startswith("http")
            else (f"https://{linkedin_match.group(0)}" if linkedin_match else "")
        ),
        "github": (
            github_match.group(0)
            if github_match and github_match.group(0).startswith("http")
            else (f"https://{github_match.group(0)}" if github_match else "")
        ),
        "location": location,
    }


def extract_resume_text_from_file(file_storage) -> tuple[str, str]:
    """Extract plain text from uploaded PDF, DOCX, TXT, or MD file."""
    raw_filename = secure_filename(file_storage.filename or "resume.txt")
    ext = raw_filename.rsplit(".", 1)[-1].lower() if "." in raw_filename else ""
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(f"Unsupported file type '.{ext}'. Allowed: PDF, DOCX, TXT, MD.")

    data = file_storage.read()
    if not data:
        raise ValueError(f"Uploaded file '{raw_filename}' is empty.")

    if ext in {"txt", "md"}:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1", errors="ignore")
        return text.strip(), ext

    if ext == "pdf":
        if not PYPDF_AVAILABLE:
            raise RuntimeError("PDF parser (pypdf) is not installed on the server.")
        reader = PdfReader(io.BytesIO(data))
        pages = []
        for page in reader.pages:
            try:
                pages.append(page.extract_text() or "")
            except Exception:
                continue
        text = "\n".join(pages).strip()
        if not text:
            # Optional OCR fallback for scanned/image-based PDFs if pdf2image + pytesseract are installed
            try:
                from pdf2image import convert_from_bytes  # type: ignore[import-not-found]
                import pytesseract  # type: ignore[import-not-found]

                images = convert_from_bytes(data, dpi=200)
                ocr_pages = [pytesseract.image_to_string(img) or "" for img in images]
                text = "\n".join(ocr_pages).strip()
            except Exception:
                text = ""
        if not text:
            raise ValueError(
                f"No extractable text found in '{raw_filename}'. This looks like a scanned/image PDF; please upload a text-based PDF, DOCX, or TXT file (or enable Tesseract OCR on the server)."
            )
        return text, ext

    if ext == "docx":
        if not DOCX_AVAILABLE:
            raise RuntimeError("DOCX parser (python-docx) is not installed on the server.")
        document = docx.Document(io.BytesIO(data))
        parts: list[str] = [p.text for p in document.paragraphs if p.text.strip()]
        for table in document.tables:
            for row in table.rows:
                row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                if row_text:
                    parts.append(row_text)
        text = "\n".join(parts).strip()
        if not text:
            raise ValueError(f"No readable text found in '{raw_filename}'.")
        return text, ext

    raise ValueError(f"Unsupported file format: {ext}")


def compute_resume_quality_score(text: str, contact: dict[str, str], skills_count: int) -> tuple[float, list[str], list[str]]:
    """Evaluate presentation quality: contact completeness, metrics, action verbs, structure."""
    score = 20.0
    strengths: list[str] = []
    gaps: list[str] = []

    if contact.get("email"):
        score += 10
    else:
        gaps.append("No email address detected in resume.")
    if contact.get("phone"):
        score += 6
    if contact.get("linkedin") or contact.get("github"):
        score += 8
        strengths.append("Includes professional profile links (LinkedIn/GitHub).")

    # Quantified impact metrics (percentages, dollar amounts, multipliers, latency/scale numbers)
    metrics_matches = re.findall(
        r"(?:\b\d+(?:\.\d+)?%|\$\d+(?:,\d{3})*(?:\.\d+)?[KMBkmb]?|\b\d+x\b|\b\d+(?:,\d{3})+\+?\s*(?:users|requests|records|rows|customers|events))",
        text,
    )
    if len(metrics_matches) >= 3:
        score += 24
        strengths.append(f"Strong quantified impact ({len(metrics_matches)} measurable metrics found).")
    elif len(metrics_matches) >= 1:
        score += 14
    else:
        gaps.append("Limited quantified achievements (consider adding %, $, or scale metrics).")

    # Action verbs
    words_lower = set(re.findall(r"[a-z]+", text.lower()))
    matched_verbs = words_lower & ACTION_VERBS
    if len(matched_verbs) >= 6:
        score += 16
        strengths.append("Uses strong action-oriented language across experience.")
    elif len(matched_verbs) >= 3:
        score += 9
    else:
        gaps.append("Few strong action verbs detected.")

    # Section completeness
    sections = 0
    for sec in ("experience", "education", "skills", "projects", "summary", "certifications"):
        if re.search(rf"\b{sec}\b", text, re.IGNORECASE):
            sections += 1
    score += min(16.0, sections * 3.5)

    # Ideal word length
    word_count = len(text.split())
    if word_count < 120:
        score -= 10
        gaps.append("Resume text appears brief; lacks detailed role descriptions.")
    elif word_count > 1800:
        score -= 4
        gaps.append("Resume is unusually long (>1,800 words).")

    if skills_count >= 8:
        strengths.append(f"Broad verified skill set ({skills_count} recognized skills).")

    return round(clamp(score, 0.0, 100.0), 1), strengths, gaps


def analyze_resume_sections(text: str, contact: dict[str, str]) -> list[dict[str, Any]]:
    """Check presence of recommended resume sections and return them in optimal order."""
    section_defs = [
        ("Contact Information", bool(contact.get("email") or contact.get("phone")), "Include name, email, phone, and LinkedIn/GitHub links at the top."),
        ("Professional Summary", bool(re.search(r"\b(summary|objective|profile|about\s+me)\b", text, re.IGNORECASE)), "Add a 2-3 line summary tailored to the target role."),
        ("Skills", bool(re.search(r"\b(skills|technologies|technical\s+skills|competencies|tools)\b", text, re.IGNORECASE)), "List key technical and domain skills clearly for ATS scanning."),
        ("Experience", bool(re.search(r"\b(experience|employment|work\s+history|career)\b", text, re.IGNORECASE)), "Highlight roles with dates, action verbs, and measurable results."),
        ("Projects", bool(re.search(r"\b(projects|portfolio|open\s+source|case\s+studies)\b", text, re.IGNORECASE)), "Showcase relevant hands-on projects with stack and outcomes."),
        ("Education", bool(re.search(r"\b(education|academic|university|bachelor|master|b\.?tech|m\.?tech|ph\.?d)\b", text, re.IGNORECASE)), "Include degree, institution, and graduation year."),
        ("Certifications", bool(re.search(r"\b(certifications?|certificates?|licenses?|aws\s+certified)\b", text, re.IGNORECASE)), "Add relevant industry certifications (e.g., AWS Certified)."),
    ]
    return [
        {"order": idx + 1, "name": name, "present": present, "tip": tip}
        for idx, (name, present, tip) in enumerate(section_defs)
    ]


def build_improvement_suggestions(
    missing_required: list[str],
    missing_preferred: list[str],
    years_exp: float,
    min_exp: float,
    contact: dict[str, str],
    quality_gaps: list[str],
    sections: list[dict[str, Any]],
) -> list[str]:
    """Generate actionable, non-generic improvement suggestions based strictly on resume text."""
    suggestions: list[str] = []
    if missing_required:
        suggestions.append(
            f"Add or demonstrate experience with required skills: {', '.join(missing_required[:5])}."
        )
    if missing_preferred:
        suggestions.append(
            f"Consider highlighting bonus preferred skills if you have them: {', '.join(missing_preferred[:4])}."
        )
    if min_exp > 0 and years_exp < min_exp:
        suggestions.append(
            f"Emphasize internships, freelance work, or major projects to bridge the experience gap ({years_exp:g} vs {min_exp:g}+ yrs)."
        )
    if not contact.get("email"):
        suggestions.append("Add a professional email address in the header.")
    if not contact.get("linkedin") and not contact.get("github"):
        suggestions.append("Include a LinkedIn or GitHub profile link to strengthen credibility.")
    for gap in quality_gaps:
        if "quantified" in gap.lower():
            suggestions.append("Add measurable impact metrics (%, $, time saved, users, or latency improvements) to bullet points.")
        elif "action verbs" in gap.lower():
            suggestions.append("Start experience bullets with strong action verbs (e.g., Built, Automated, Scaled, Reduced).")
    for sec in sections:
        if not sec["present"] and sec["name"] in {"Professional Summary", "Skills", "Experience", "Education", "Projects"}:
            suggestions.append(f"Add a '{sec['name']}' section — {sec['tip']}")
    return suggestions[:8]


def evaluate_candidate_for_job(resume_text: str, job: dict[str, Any], filename: str = "") -> dict[str, Any]:
    """Run full explainable AI/NLP evaluation of a resume against a Job Description."""
    required_skills = normalize_skill_list(job.get("required_skills", []))
    preferred_skills = normalize_skill_list(job.get("preferred_skills", []))
    all_job_skills = required_skills + [s for s in preferred_skills if s.lower() not in {r.lower() for r in required_skills}]

    detected_skills = extract_skills_from_text(resume_text, extra_skills=all_job_skills)
    detected_lower = {s.lower() for s in detected_skills}

    matched_required = [s for s in required_skills if s.lower() in detected_lower]
    missing_required = [s for s in required_skills if s.lower() not in detected_lower]
    matched_preferred = [s for s in preferred_skills if s.lower() in detected_lower]
    missing_preferred = [s for s in preferred_skills if s.lower() not in detected_lower]

    # 1. Skills Match Score
    req_ratio = (len(matched_required) / len(required_skills)) if required_skills else 1.0
    pref_ratio = (len(matched_preferred) / len(preferred_skills)) if preferred_skills else req_ratio
    if required_skills and preferred_skills:
        skills_score = (req_ratio * 0.78 + pref_ratio * 0.22) * 100.0
    elif required_skills:
        skills_score = req_ratio * 100.0
    else:
        skills_score = min(100.0, len(detected_skills) * 10.0)
    skills_score = round(clamp(skills_score), 1)

    # 2. Semantic / TF-IDF Similarity Score
    job_corpus = " ".join(
        [
            job.get("title", ""),
            job.get("description", ""),
            " ".join(required_skills) * 2,
            " ".join(preferred_skills),
        ]
    )
    semantic_score = compute_tfidf_cosine(job_corpus, resume_text)

    # 3. Experience Fit Score
    years_exp = extract_years_experience(resume_text)
    min_exp = safe_float(job.get("min_experience", 0), 0.0)
    if min_exp <= 0:
        exp_score = min(100.0, 65.0 + years_exp * 8.0)
    elif years_exp >= min_exp:
        bonus = min(15.0, (years_exp - min_exp) * 3.0)
        exp_score = min(100.0, 88.0 + bonus)
    else:
        exp_score = (years_exp / max(1.0, min_exp)) * 82.0
    exp_score = round(clamp(exp_score), 1)

    # 4. Education + Resume Quality Score
    education = extract_education(resume_text)
    req_edu = job.get("education_level", "Bachelor")
    cand_rank = EDUCATION_RANK.get(education, 0)
    req_rank = EDUCATION_RANK.get(req_edu, 0)
    if req_rank == 0:
        edu_fit = 85.0 if cand_rank > 0 else 75.0
    elif cand_rank >= req_rank:
        edu_fit = 95.0 if cand_rank == req_rank else 100.0
    elif cand_rank == 0:
        edu_fit = 45.0
    else:
        edu_fit = max(40.0, 90.0 - (req_rank - cand_rank) * 22.0)

    contact = extract_contact_info(resume_text, filename=filename)
    quality_score, quality_strengths, quality_gaps = compute_resume_quality_score(
        resume_text, contact, len(detected_skills)
    )
    # Combined education & quality dimension for the 4th weighted slot
    edu_quality_score = round(clamp(edu_fit * 0.55 + quality_score * 0.45), 1)

    # Weighted overall score
    raw_weights = job.get("weights") or DEFAULT_WEIGHTS
    w_skills = max(0.0, safe_float(raw_weights.get("skills", 40), 40))
    w_semantic = max(0.0, safe_float(raw_weights.get("semantic", 25), 25))
    w_exp = max(0.0, safe_float(raw_weights.get("experience", 20), 20))
    w_edu = max(0.0, safe_float(raw_weights.get("education", 15), 15))
    w_total = w_skills + w_semantic + w_exp + w_edu
    if w_total <= 0:
        w_skills, w_semantic, w_exp, w_edu, w_total = 40.0, 25.0, 20.0, 15.0, 100.0

    overall = (
        skills_score * (w_skills / w_total)
        + semantic_score * (w_semantic / w_total)
        + exp_score * (w_exp / w_total)
        + edu_quality_score * (w_edu / w_total)
    )
    overall = round(clamp(overall), 1)

    # Fit tier label (aligned with Dashboard >=80% strong match KPI)
    if overall >= 80:
        fit_label = "Strong Match"
    elif overall >= 65:
        fit_label = "Good Match"
    elif overall >= 45:
        fit_label = "Moderate Match"
    else:
        fit_label = "Weak Match"

    # Build explainable strengths & gaps
    strengths: list[str] = []
    gaps: list[str] = []

    if required_skills:
        if not missing_required:
            strengths.append(f"Meets 100% of required skills ({len(matched_required)}/{len(required_skills)}).")
        elif req_ratio >= 0.7:
            strengths.append(
                f"Covers {len(matched_required)}/{len(required_skills)} required skills ({', '.join(matched_required[:4])})."
            )
        if missing_required:
            gaps.append(f"Missing required skills: {', '.join(missing_required[:5])}.")

    if matched_preferred:
        strengths.append(f"Bonus preferred skills matched: {', '.join(matched_preferred[:4])}.")

    if min_exp > 0:
        if years_exp >= min_exp:
            strengths.append(f"Experience ({years_exp:g} yrs) meets or exceeds {min_exp:g}+ yr requirement.")
        else:
            gaps.append(f"Below experience target ({years_exp:g} yrs detected vs. {min_exp:g}+ yrs required).")

    if req_rank > 0 and cand_rank < req_rank:
        gaps.append(f"Education ({education}) is below preferred {req_edu} level.")
    elif req_rank > 0 and cand_rank >= req_rank:
        strengths.append(f"Education requirement satisfied ({education}).")

    strengths.extend(quality_strengths[:2])
    gaps.extend(quality_gaps[:2])

    summary = (
        f"{fit_label} ({overall:.1f}%) for {job.get('title', 'target role')}. "
        f"Matched {len(matched_required)}/{len(required_skills)} required skills"
        + (f" and {len(matched_preferred)}/{len(preferred_skills)} preferred skills" if preferred_skills else "")
        + f" with {years_exp:g} yrs estimated experience and {education if education != 'None' else 'unspecified'} education."
    )

    recommended_sections = analyze_resume_sections(resume_text, contact)
    suggestions = build_improvement_suggestions(
        missing_required=missing_required,
        missing_preferred=missing_preferred,
        years_exp=years_exp,
        min_exp=min_exp,
        contact=contact,
        quality_gaps=quality_gaps,
        sections=recommended_sections,
    )

    return {
        "contact": contact,
        "years_experience": years_exp,
        "education_level": education,
        "skills": detected_skills,
        "matched_required": matched_required,
        "missing_required": missing_required,
        "matched_preferred": matched_preferred,
        "missing_preferred": missing_preferred,
        "scores": {
            "overall": overall,
            "skills": skills_score,
            "semantic": semantic_score,
            "experience": exp_score,
            "education": round(edu_fit, 1),
            "quality": quality_score,
            "edu_quality": edu_quality_score,
        },
        "fit_label": fit_label,
        "strengths": strengths[:6],
        "gaps": gaps[:6],
        "recommended_sections": recommended_sections,
        "suggestions": suggestions,
        "summary": summary,
    }


def highlight_resume_html(resume_text: str, matched_skills: list[str]) -> str:
    """Escape resume text safely and highlight matched skill terms for display."""
    safe_text = str(escape(resume_text or ""))
    terms: list[str] = []
    seen: set[str] = set()
    for skill in matched_skills:
        candidates = [skill] + SKILL_TAXONOMY.get(skill, [])
        for t in candidates:
            tl = t.lower()
            if tl not in seen and (len(tl) > 2 or tl in {"go", "c#", "ai", "ml", "s3"}):
                seen.add(tl)
                terms.append(t)
    # Sort longest first so multi-word phrases highlight cleanly before substrings
    terms.sort(key=len, reverse=True)
    if not terms:
        return safe_text

    pattern = re.compile(
        r"(?<![A-Za-z0-9])(" + "|".join(re.escape(str(escape(t))) for t in terms) + r")(?![A-Za-z0-9])",
        re.IGNORECASE,
    )
    return pattern.sub(r'<mark class="skill-hl">\1</mark>', safe_text)


# =============================================================================
# Seed Data (Resume Analyzer Domain-Specific)
# =============================================================================


def build_seed_data() -> dict[str, Any]:
    now = utc_now_iso()
    jobs = [
        {
            "job_id": "job_cloud_py",
            "title": "Senior Cloud & Python Engineer",
            "department": "Platform Engineering",
            "location": "Remote (US / India)",
            "employment_type": "Full-Time",
            "salary_range": "$130k - $165k",
            "description": (
                "We are looking for a Senior Cloud & Python Engineer to design and operate scalable "
                "microservices and event-driven APIs on AWS. You will build backend services in Python "
                "and Flask/FastAPI, model high-throughput NoSQL data in Amazon DynamoDB, automate IAM "
                "least-privilege access and EC2 deployments, and implement real-time alerting with Amazon SNS. "
                "Experience with Docker, CI/CD pipelines, and observability is highly valued."
            ),
            "required_skills": ["Python", "AWS", "Flask", "DynamoDB", "SNS", "IAM", "REST APIs", "Docker"],
            "preferred_skills": ["Terraform", "EC2", "CI/CD", "Kubernetes", "Boto3", "CloudWatch"],
            "min_experience": 4,
            "education_level": "Bachelor",
            "weights": {"skills": 40, "semantic": 25, "experience": 20, "education": 15},
            "status": "Open",
            "created_at": "2026-12-01T09:00:00+00:00",
            "updated_at": now,
        },
        {
            "job_id": "job_ai_ml",
            "title": "AI / ML Engineer (NLP & Ranking)",
            "department": "Applied AI",
            "location": "Bengaluru / Hybrid",
            "employment_type": "Full-Time",
            "salary_range": "$140k - $180k",
            "description": (
                "Join our Applied AI team to build production NLP pipelines, semantic search, and "
                "candidate ranking models. You will fine-tune transformers with PyTorch and Hugging Face, "
                "design RAG workflows using LangChain, evaluate model drift with MLOps tooling, and deploy "
                "inference APIs on AWS. Strong Python, statistics, and feature engineering fundamentals required."
            ),
            "required_skills": ["Python", "Machine Learning", "NLP", "PyTorch", "Scikit-learn", "AWS", "SQL"],
            "preferred_skills": ["Deep Learning", "LangChain", "Hugging Face", "MLOps", "Docker", "FastAPI"],
            "min_experience": 3,
            "education_level": "Master",
            "weights": {"skills": 42, "semantic": 28, "experience": 18, "education": 12},
            "status": "Open",
            "created_at": "2026-12-04T10:30:00+00:00",
            "updated_at": now,
        },
        {
            "job_id": "job_fullstack",
            "title": "Full-Stack React & Node Developer",
            "department": "Product Engineering",
            "location": "Austin, TX (Hybrid)",
            "employment_type": "Full-Time",
            "salary_range": "$115k - $145k",
            "description": (
                "Build crisp, accessible customer-facing web applications using React, TypeScript, "
                "Tailwind CSS, and Node.js backend APIs backed by PostgreSQL. Collaborate closely with "
                "designers on responsive UI/UX, write automated Jest and Cypress tests, and ship features "
                "rapidly via GitHub Actions CI/CD."
            ),
            "required_skills": ["JavaScript", "TypeScript", "React", "Node.js", "PostgreSQL", "HTML5", "CSS3", "REST APIs"],
            "preferred_skills": ["Next.js", "Tailwind CSS", "Docker", "Jest", "CI/CD", "GitHub Actions"],
            "min_experience": 3,
            "education_level": "Bachelor",
            "weights": {"skills": 40, "semantic": 25, "experience": 20, "education": 15},
            "status": "Open",
            "created_at": "2026-12-06T14:15:00+00:00",
            "updated_at": now,
        },
        {
            "job_id": "job_data_bi",
            "title": "Data Analyst & BI Specialist",
            "department": "Business Intelligence",
            "location": "New York, NY / Remote",
            "employment_type": "Full-Time",
            "salary_range": "$95k - $125k",
            "description": (
                "Transform raw product and recruiting funnel data into executive dashboards and actionable "
                "insights. Strong SQL, Python (Pandas), Power BI or Tableau, data modeling, and A/B testing "
                "statistics are essential. You will partner with leadership on KPI reporting and ETL automation."
            ),
            "required_skills": ["SQL", "Python", "Power BI", "Tableau", "Excel", "Statistics", "Data Modeling"],
            "preferred_skills": ["Pandas", "dbt", "Snowflake", "ETL", "Stakeholder Management", "Looker"],
            "min_experience": 2,
            "education_level": "Bachelor",
            "weights": {"skills": 40, "semantic": 25, "experience": 20, "education": 15},
            "status": "Open",
            "created_at": "2026-12-08T11:00:00+00:00",
            "updated_at": now,
        },
    ]

    raw_candidates = [
        # --- Senior Cloud & Python Engineer ---
        {
            "candidate_id": "cand_ananya_rao",
            "job_id": "job_cloud_py",
            "filename": "Ananya_Rao_Cloud_Python_Resume.pdf",
            "file_type": "pdf",
            "status": "Shortlisted",
            "interview_date": "2026-12-27 15:00",
            "created_at": "2026-12-10T09:15:00+00:00",
            "notes": [
                {
                    "note_id": "note_1",
                    "author": "Hiring Team",
                    "text": "Strong hands-on DynamoDB single-table & IAM instance profile experience. Fast-track to system design round.",
                    "created_at": "2026-12-11T11:20:00+00:00",
                }
            ],
            "resume_text": """Ananya Rao
Bengaluru, India | ananya.rao@cloudmail.dev | +91 98450 22190
linkedin.com/in/ananya-rao-cloud | github.com/ananyarao

Summary
Senior Cloud & Python Engineer with 6+ years of experience building fault-tolerant REST APIs, serverless event pipelines, and multi-region AWS architectures.

Experience
Lead Backend Engineer | FinPulse Systems | Jan 2022 - Present
- Architected Python Flask and FastAPI microservices on Amazon EC2 Auto Scaling groups handling 18,000 requests/min with 99.98% uptime.
- Designed Amazon DynamoDB schemas with GSIs and Boto3 SDK integration, cutting p95 read latency by 42%.
- Automated Amazon SNS and SQS alert workflows for fraud detection and real-time operational notifications.
- Implemented least-privilege AWS IAM roles and EC2 instance profiles across 12 production accounts, eliminating static keys.
- Built Docker container images and Terraform modules deployed via GitHub Actions CI/CD pipelines.

Software Engineer | OrbitCloud Labs | Jun 2019 - Dec 2021
- Developed internal Python Flask automation APIs integrating AWS S3, Lambda, and CloudWatch dashboards.
- Reduced monthly cloud infrastructure spend by $48,000 through right-sizing EC2 workloads and DynamoDB capacity modes.
- Mentored 4 junior developers on unit testing with Pytest and REST APIs design standards.

Skills
Python, Flask, FastAPI, AWS, EC2, DynamoDB, SNS, SQS, IAM, Boto3, S3, CloudWatch, Docker, Kubernetes, Terraform, CI/CD, GitHub Actions, REST APIs, PostgreSQL, Linux, Git, Pytest

Education
Bachelor of Technology in Computer Science | NIT Surathkal | 2015 - 2019""",
        },
        {
            "candidate_id": "cand_marcus_chen",
            "job_id": "job_cloud_py",
            "filename": "Marcus_Chen_Backend_CV.docx",
            "file_type": "docx",
            "status": "Interview",
            "interview_date": "2026-12-26 17:30",
            "created_at": "2026-12-11T14:40:00+00:00",
            "notes": [
                {
                    "note_id": "note_2",
                    "author": "Tech Recruiter",
                    "text": "Solid Kubernetes & AWS background. Verify depth on SNS fan-out patterns during technical interview.",
                    "created_at": "2026-12-12T08:05:00+00:00",
                }
            ],
            "resume_text": """Marcus Chen
Seattle, WA | marcus.chen@devstack.io | (206) 555-0148
linkedin.com/in/marcus-chen-dev | github.com/mchen-infra

Professional Summary
Cloud Backend Engineer with 5 years of experience delivering resilient Python services, REST APIs, and containerized deployments on AWS.

Experience
Senior Software Engineer | Northstar Logistics | Mar 2022 - Present
- Engineered Python microservices with Flask and Django REST Framework deployed via Docker and Kubernetes (EKS).
- Migrated legacy reporting workloads to Amazon DynamoDB and AWS S3, improving throughput by 3x.
- Configured IAM policies, VPC networking, and CloudWatch alarms to improve SOC2 audit readiness.
- Streamlined CI/CD release cadence from weekly to daily deployments using Jenkins and GitHub Actions.

Software Engineer | HarborTech | Jul 2020 - Feb 2022
- Built Python REST APIs backed by PostgreSQL and Redis supporting 120,000 active users.
- Integrated Amazon SNS notifications for shipment status updates across email and SMS channels.
- Improved automated test coverage from 48% to 89% with Pytest.

Skills
Python, Flask, Django, AWS, DynamoDB, SNS, IAM, S3, CloudWatch, Docker, Kubernetes, CI/CD, Jenkins, REST APIs, PostgreSQL, Redis, Linux, Git, Pytest, Microservices

Education
Master of Science in Computer Science | University of Washington | 2018 - 2020""",
        },
        {
            "candidate_id": "cand_rohan_patel",
            "job_id": "job_cloud_py",
            "filename": "Rohan_Patel_Software_Engineer.pdf",
            "file_type": "pdf",
            "status": "New",
            "interview_date": "",
            "created_at": "2026-12-14T16:10:00+00:00",
            "notes": [],
            "resume_text": """Rohan Patel
Austin, TX | rohan.patel@mailservice.com | (512) 555-0192
github.com/rohanp-py

Summary
Software Engineer with 2.5 years of experience building Python web applications and REST APIs with Flask and PostgreSQL.

Experience
Software Developer | BrightLine Apps | Jul 2023 - Present
- Built CRUD APIs using Python Flask and SQLAlchemy serving 15,000 daily users.
- Containerized backend services using Docker for local development and staging environments.
- Deployed basic web apps on AWS EC2 instances and stored user files in S3.

Junior Developer | PixelForge | Jan 2022 - Jun 2023
- Maintained internal dashboards using HTML5, CSS3, JavaScript, and Python scripts.
- Wrote automated unit tests and improved bug turnaround time by 25%.

Skills
Python, Flask, REST APIs, AWS, EC2, S3, Docker, PostgreSQL, Git, Linux, HTML5, CSS3, JavaScript

Education
Bachelor of Science in Software Engineering | UT Dallas | 2018 - 2022""",
        },
        {
            "candidate_id": "cand_claire_dubois",
            "job_id": "job_cloud_py",
            "filename": "Claire_Dubois_Java_Resume.txt",
            "file_type": "txt",
            "status": "Rejected",
            "interview_date": "",
            "created_at": "2026-12-15T10:05:00+00:00",
            "notes": [
                {
                    "note_id": "note_3",
                    "author": "Hiring Team",
                    "text": "Strong enterprise Java engineer, but lacks Python/Flask/DynamoDB alignment for this specific role.",
                    "created_at": "2026-12-16T09:00:00+00:00",
                }
            ],
            "resume_text": """Claire Dubois
Toronto, Canada | claire.dubois@entjava.ca | (416) 555-0133

Summary
Enterprise Java developer with 5 years of experience building banking services with Spring Boot, Oracle SQL, and Azure.

Experience
Backend Developer | MapleBank Corp | 2021 - Present
- Developed Spring Boot REST APIs deployed to Microsoft Azure App Service.
- Optimized batch settlement jobs reducing nightly processing time by 30%.

Java Developer | CoreFin Solutions | 2019 - 2021
- Maintained monolithic Java 11 applications and SOAP web services.

Skills
Java, Spring Boot, Azure, SQL, REST APIs, Git, Agile, Unit Testing

Education
Bachelor of Science in Computer Science | McGill University | 2015 - 2019""",
        },
        # --- AI / ML Engineer ---
        {
            "candidate_id": "cand_priya_menon",
            "job_id": "job_ai_ml",
            "filename": "Priya_Menon_ML_NLP_Resume.pdf",
            "file_type": "pdf",
            "status": "Offer",
            "interview_date": "2026-12-20 14:00",
            "created_at": "2026-12-09T11:30:00+00:00",
            "notes": [
                {
                    "note_id": "note_4",
                    "author": "VP Applied AI",
                    "text": "Unanimous hire recommendation. Excellent benchmark rigor and real RAG/ranking production wins.",
                    "created_at": "2026-12-21T16:45:00+00:00",
                }
            ],
            "resume_text": """Priya Menon
Bengaluru, India | priya.menon@ailab.dev | +91 99001 44512
linkedin.com/in/priya-menon-nlp | github.com/priyamenon-ml

Summary
Applied AI / ML Engineer with 5+ years of experience shipping production NLP ranking engines, transformer fine-tuning pipelines, and LLM-powered RAG services on AWS.

Experience
Senior ML Engineer | TalentGraph AI | Apr 2022 - Present
- Architected semantic resume-to-job ranking engine using PyTorch, Hugging Face transformers, and Scikit-learn, increasing recruiter shortlist precision by 34%.
- Built LangChain RAG evaluation pipeline with automated offline metrics across 45,000 documents.
- Deployed FastAPI inference microservices in Docker on AWS SageMaker and ECS, cutting inference cost by 28%.
- Established MLOps monitoring with MLflow for data drift and model accuracy tracking.

Machine Learning Engineer | InsightFlow | Jul 2020 - Mar 2022
- Engineered NLP entity extraction and skill taxonomy models in Python achieving 0.91 F1 score.
- Built ETL feature pipelines with SQL, Pandas, and Apache Airflow.

Skills
Python, Machine Learning, Deep Learning, NLP, PyTorch, Hugging Face, LangChain, Scikit-learn, MLOps, FastAPI, Docker, AWS, SQL, Pandas, NumPy, Statistics, Airflow, Feature Engineering

Education
Master of Technology in Artificial Intelligence | IISc Bengaluru | 2018 - 2020""",
        },
        {
            "candidate_id": "cand_daniel_kim",
            "job_id": "job_ai_ml",
            "filename": "Daniel_Kim_DataScientist_CV.pdf",
            "file_type": "pdf",
            "status": "Shortlisted",
            "interview_date": "2026-12-28 11:00",
            "created_at": "2026-12-12T07:50:00+00:00",
            "notes": [],
            "resume_text": """Daniel Kim
San Jose, CA | daniel.kim@mlworks.io | (408) 555-0174
linkedin.com/in/danielkim-ds | github.com/dkim-ml

Summary
Machine Learning Engineer with 4 years of experience in NLP, recommendation systems, and cloud-native Python model serving.

Experience
ML Engineer | SearchCraft | Jan 2022 - Present
- Built candidate and product search rankers using PyTorch, Scikit-learn, and TF-IDF embeddings, lifting click-through rate by 19%.
- Fine-tuned transformer classifiers from Hugging Face for automated document tagging.
- Wrote production Python and SQL pipelines on AWS S3 and Redshift with Docker deployment.

Data Scientist | Verve Media | Jun 2020 - Dec 2021
- Developed A/B testing frameworks and churn models using Pandas, NumPy, and SQL.
- Improved weekly reporting reliability and reduced query time by 40%.

Skills
Python, Machine Learning, NLP, PyTorch, TensorFlow, Scikit-learn, Hugging Face, AWS, SQL, Docker, Pandas, NumPy, Statistics, Feature Engineering

Education
Master of Science in Data Science | UC San Diego | 2018 - 2020""",
        },
        {
            "candidate_id": "cand_nina_sharma",
            "job_id": "job_ai_ml",
            "filename": "Nina_Sharma_Junior_ML.docx",
            "file_type": "docx",
            "status": "New",
            "interview_date": "",
            "created_at": "2026-12-16T13:20:00+00:00",
            "notes": [],
            "resume_text": """Nina Sharma
Hyderabad, India | nina.sharma@uni-mail.edu | +91 90002 88101
github.com/ninasharma-ai

Summary
Entry-level ML Engineer with 1.5 years of experience in Python, Scikit-learn, and NLP coursework projects.

Experience
Associate Data Engineer | DataBridge | Jul 2024 - Present
- Created Python preprocessing scripts using Pandas and SQL for customer sentiment datasets.
- Experimented with Scikit-learn logistic regression and random forest baselines.

Skills
Python, Machine Learning, Scikit-learn, Pandas, NumPy, SQL, Git, Statistics

Education
Bachelor of Technology in Computer Science | IIIT Hyderabad | 2020 - 2024""",
        },
        # --- Full-Stack React & Node Developer ---
        {
            "candidate_id": "cand_sofia_mendez",
            "job_id": "job_fullstack",
            "filename": "Sofia_Mendez_FullStack_Resume.pdf",
            "file_type": "pdf",
            "status": "Interview",
            "interview_date": "2026-12-29 10:00",
            "created_at": "2026-12-10T15:00:00+00:00",
            "notes": [
                {
                    "note_id": "note_5",
                    "author": "Frontend Lead",
                    "text": "Clean TypeScript portfolio and great accessibility mindset. Strong match for product squad.",
                    "created_at": "2026-12-13T10:30:00+00:00",
                }
            ],
            "resume_text": """Sofia Mendez
Austin, TX | sofia.mendez@webcraft.dev | (512) 555-0166
linkedin.com/in/sofia-mendez-ui | github.com/sofiamendez

Summary
Full-Stack Engineer with 4.5 years of experience building high-performing React, Next.js, TypeScript, and Node.js applications with PostgreSQL.

Experience
Senior Frontend & Full-Stack Developer | RelayHQ | Feb 2022 - Present
- Shipped design system components in React, TypeScript, HTML5, CSS3, and Tailwind CSS, cutting UI regression bugs by 45%.
- Designed Node.js and Express.js REST APIs with PostgreSQL serving 85,000 monthly active users.
- Automated testing with Jest and Cypress and streamlined releases via GitHub Actions CI/CD pipelines.
- Improved Lighthouse accessibility score from 74 to 98 (WCAG compliant responsive design).

Software Engineer | StudioPulse | Jun 2020 - Jan 2022
- Built customer analytics portals with React, Redux, and Node.js inside Docker containers.
- Reduced bundle size by 38% via code splitting and Vite optimization.

Skills
JavaScript, TypeScript, React, Next.js, Node.js, Express.js, PostgreSQL, HTML5, CSS3, Tailwind CSS, REST APIs, Redux, Docker, Jest, Cypress, CI/CD, GitHub Actions, Git, Responsive Design, UI/UX

Education
Bachelor of Science in Computer Science | University of Texas at Austin | 2016 - 2020""",
        },
        {
            "candidate_id": "cand_liam_oconnor",
            "job_id": "job_fullstack",
            "filename": "Liam_OConnor_Frontend_CV.pdf",
            "file_type": "pdf",
            "status": "Shortlisted",
            "interview_date": "",
            "created_at": "2026-12-13T12:00:00+00:00",
            "notes": [],
            "resume_text": """Liam O'Connor
Chicago, IL | liam.oconnor@frontend.io | (312) 555-0118
github.com/liamoconnor-dev

Summary
Full-Stack JavaScript developer with 3.5 years of experience crafting React and Node.js web apps backed by PostgreSQL and MongoDB.

Experience
Full-Stack Developer | CartFlow | May 2022 - Present
- Developed checkout and dashboard interfaces using React, TypeScript, HTML5, CSS3, and Tailwind CSS.
- Built REST APIs with Node.js, Express.js, and PostgreSQL handling $2M+ in monthly transactions.
- Wrote Jest unit tests and maintained GitHub Actions CI/CD workflows.

Web Developer | ClearView Digital | Jun 2021 - Apr 2022
- Delivered responsive marketing and SaaS landing pages using JavaScript and React.

Skills
JavaScript, TypeScript, React, Node.js, Express.js, PostgreSQL, MongoDB, HTML5, CSS3, Tailwind CSS, REST APIs, Jest, GitHub Actions, CI/CD, Git

Education
Bachelor of Science in Information Technology | DePaul University | 2017 - 2021""",
        },
        {
            "candidate_id": "cand_arjun_verma",
            "job_id": "job_fullstack",
            "filename": "Arjun_Verma_WebDev.txt",
            "file_type": "txt",
            "status": "New",
            "interview_date": "",
            "created_at": "2026-12-17T08:45:00+00:00",
            "notes": [],
            "resume_text": """Arjun Verma
Pune, India | arjun.verma@mail.dev | +91 98230 11223

Summary
Frontend developer with 2 years of experience using React, JavaScript, HTML5, and CSS3.

Experience
Frontend Developer | WebSprout | Jan 2024 - Present
- Created reusable React UI pages and integrated external REST APIs.
- Collaborated with backend team to resolve responsive layout bugs on mobile devices.

Skills
JavaScript, React, HTML5, CSS3, REST APIs, Git, Responsive Design

Education
Bachelor of Engineering in IT | Pune University | 2019 - 2023""",
        },
        # --- Data Analyst & BI Specialist ---
        {
            "candidate_id": "cand_maya_lin",
            "job_id": "job_data_bi",
            "filename": "Maya_Lin_BI_Analyst.pdf",
            "file_type": "pdf",
            "status": "Shortlisted",
            "interview_date": "2026-12-30 16:00",
            "created_at": "2026-12-11T17:10:00+00:00",
            "notes": [
                {
                    "note_id": "note_6",
                    "author": "BI Manager",
                    "text": "Impressed by Snowflake + dbt + Power BI ownership and executive storytelling metrics.",
                    "created_at": "2026-12-12T15:00:00+00:00",
                }
            ],
            "resume_text": """Maya Lin
New York, NY | maya.lin@analyticspro.io | (212) 555-0154
linkedin.com/in/maya-lin-analytics

Summary
Data Analyst & BI Specialist with 4 years of experience building executive Power BI and Tableau dashboards, SQL data models, and Python automation pipelines.

Experience
Senior Data Analyst | GrowthPeak | Mar 2022 - Present
- Designed star-schema data modeling in Snowflake using dbt and SQL, reducing weekly reporting prep by 14 hours.
- Built 20+ Power BI and Tableau KPI dashboards with DAX for C-suite stakeholder management.
- Automated cohort retention analysis and A/B testing statistics using Python and Pandas.
- Saved $120,000 annually by identifying funnel drop-offs across enterprise onboarding.

Data Analyst | MetroRetail | Jun 2021 - Feb 2022
- Built Excel pivot tables, SQL extracts, and Looker dashboards tracking regional inventory turnover.

Skills
SQL, Python, Pandas, Power BI, Tableau, Looker, Excel, Statistics, Data Modeling, dbt, Snowflake, ETL, DAX, Stakeholder Management, Data Visualization

Education
Master of Science in Business Analytics | NYU Stern | 2019 - 2021""",
        },
        {
            "candidate_id": "cand_ethan_brooks",
            "job_id": "job_data_bi",
            "filename": "Ethan_Brooks_Data_Analyst.docx",
            "file_type": "docx",
            "status": "New",
            "interview_date": "",
            "created_at": "2026-12-15T18:25:00+00:00",
            "notes": [],
            "resume_text": """Ethan Brooks
Boston, MA | ethan.brooks@bi-mail.com | (617) 555-0181
linkedin.com/in/ethanbrooks-data

Summary
Business Intelligence Analyst with 3 years of experience creating Tableau dashboards, SQL reporting queries, and Excel financial models.

Experience
Data Analyst | Beacon Health | Jun 2022 - Present
- Wrote complex SQL queries and maintained Tableau dashboards monitoring patient appointment throughput.
- Automated monthly KPI decks in Excel and Power BI, improving reporting turnaround by 35%.
- Collaborated on basic ETL validation checks and statistical variance reports.

Skills
SQL, Tableau, Power BI, Excel, Statistics, ETL, Data Visualization, Stakeholder Management

Education
Bachelor of Science in Economics | Boston University | 2018 - 2022""",
        },
    ]

    jobs_by_id = {j["job_id"]: j for j in jobs}
    candidates: list[dict[str, Any]] = []
    for raw in raw_candidates:
        job = jobs_by_id[raw["job_id"]]
        analysis = evaluate_candidate_for_job(raw["resume_text"], job, filename=raw["filename"])
        candidates.append(
            {
                "candidate_id": raw["candidate_id"],
                "job_id": raw["job_id"],
                "name": analysis["contact"]["name"],
                "email": analysis["contact"]["email"],
                "phone": analysis["contact"]["phone"],
                "location": analysis["contact"]["location"],
                "linkedin": analysis["contact"]["linkedin"],
                "github": analysis["contact"]["github"],
                "filename": raw["filename"],
                "file_type": raw["file_type"],
                "resume_text": raw["resume_text"],
                "summary": analysis["summary"],
                "years_experience": analysis["years_experience"],
                "education_level": analysis["education_level"],
                "skills": analysis["skills"],
                "matched_required": analysis["matched_required"],
                "missing_required": analysis["missing_required"],
                "matched_preferred": analysis["matched_preferred"],
                "missing_preferred": analysis["missing_preferred"],
                "scores": analysis["scores"],
                "fit_label": analysis["fit_label"],
                "strengths": analysis["strengths"],
                "gaps": analysis["gaps"],
                "status": raw["status"],
                "interview_date": raw["interview_date"],
                "notes": raw["notes"],
                "created_at": raw["created_at"],
                "updated_at": now,
            }
        )

    notifications = [
        {
            "event_id": "evt_seed_01",
            "event_type": "high_match_alert",
            "subject": "[Resume Analyzer] Strong Match Alert: Priya Menon",
            "message": "Priya Menon scored 94%+ for AI / ML Engineer (NLP & Ranking). Automatic high-match alert triggered for hiring manager review.",
            "recipient": "hiring-alerts@resume-analyzer.local",
            "candidate_id": "cand_priya_menon",
            "job_id": "job_ai_ml",
            "delivery_mode": "local_simulated",
            "status": "simulated",
            "sns_message_id": "sim-msg-8a42c91f",
            "error_message": "",
            "created_at": "2026-12-09T11:30:05+00:00",
        },
        {
            "event_id": "evt_seed_02",
            "event_type": "high_match_alert",
            "subject": "[Resume Analyzer] Strong Match Alert: Ananya Rao",
            "message": "Ananya Rao scored strongly for Senior Cloud & Python Engineer (Python, AWS, Flask, DynamoDB, SNS, IAM matched).",
            "recipient": "hiring-alerts@resume-analyzer.local",
            "candidate_id": "cand_ananya_rao",
            "job_id": "job_cloud_py",
            "delivery_mode": "local_simulated",
            "status": "simulated",
            "sns_message_id": "sim-msg-3d19e7b2",
            "error_message": "",
            "created_at": "2026-12-10T09:15:08+00:00",
        },
        {
            "event_id": "evt_seed_03",
            "event_type": "status_change",
            "subject": "[Resume Analyzer] Interview Scheduled: Marcus Chen",
            "message": "Candidate Marcus Chen moved to 'Interview' for Senior Cloud & Python Engineer (scheduled 2026-12-26 17:30).",
            "recipient": "hiring-alerts@resume-analyzer.local",
            "candidate_id": "cand_marcus_chen",
            "job_id": "job_cloud_py",
            "delivery_mode": "local_simulated",
            "status": "simulated",
            "sns_message_id": "sim-msg-7c04f1a8",
            "error_message": "",
            "created_at": "2026-12-12T08:10:00+00:00",
        },
        {
            "event_id": "evt_seed_04",
            "event_type": "status_change",
            "subject": "[Resume Analyzer] Offer Stage: Priya Menon",
            "message": "Candidate Priya Menon was moved to 'Offer' stage for AI / ML Engineer (NLP & Ranking).",
            "recipient": "hiring-alerts@resume-analyzer.local",
            "candidate_id": "cand_priya_menon",
            "job_id": "job_ai_ml",
            "delivery_mode": "local_simulated",
            "status": "simulated",
            "sns_message_id": "sim-msg-b52e19c0",
            "error_message": "",
            "created_at": "2026-12-21T16:46:00+00:00",
        },
    ]

    return {
        "settings": {
            "high_match_threshold": HIGH_MATCH_THRESHOLD_DEFAULT,
            "notification_recipient": "hiring-alerts@resume-analyzer.local",
            "auto_alert_enabled": True,
        },
        "jobs": jobs,
        "candidates": candidates,
        "notifications": notifications,
    }


# =============================================================================
# Data Persistence Layer (Clear Separation: Local Demo vs AWS DynamoDB + SNS)
# =============================================================================


class LocalDemoStore:
    """Thread-safe persistent JSON store under instance/demo_data.json."""

    mode = "demo"

    def __init__(self, filepath: Path) -> None:
        self.filepath = filepath
        self._lock = threading.RLock()
        self._ensure_initialized()

    def _ensure_initialized(self) -> None:
        with self._lock:
            if not self.filepath.exists():
                self.filepath.parent.mkdir(parents=True, exist_ok=True)
                bundled_seed = BASE_DIR / "instance" / "demo_data.json"
                if self.filepath != bundled_seed and bundled_seed.exists():
                    try:
                        with open(bundled_seed, "r", encoding="utf-8") as src_fh:
                            seed_data = json.load(src_fh)
                        if isinstance(seed_data, dict) and "jobs" in seed_data:
                            self._write_unsafe(seed_data)
                            logger.info("Copied initial demo database to %s", self.filepath)
                            return
                    except (json.JSONDecodeError, OSError):
                        pass
                self._write_unsafe(build_seed_data())
                logger.info("Initialized local demo database at %s", self.filepath)
            else:
                try:
                    data = self._read_unsafe()
                    if not isinstance(data, dict) or "jobs" not in data:
                        self._write_unsafe(build_seed_data())
                except (json.JSONDecodeError, OSError):
                    self._write_unsafe(build_seed_data())

    def _read_unsafe(self) -> dict[str, Any]:
        with open(self.filepath, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def _write_unsafe(self, data: dict[str, Any]) -> None:
        self.filepath.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.filepath.with_suffix(".json.tmp")
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
        os.replace(tmp_path, self.filepath)

    # --- Settings ---
    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            data = self._read_unsafe()
            return dict(
                data.get(
                    "settings",
                    {
                        "high_match_threshold": HIGH_MATCH_THRESHOLD_DEFAULT,
                        "notification_recipient": "hiring-alerts@resume-analyzer.local",
                        "auto_alert_enabled": True,
                    },
                )
            )

    def update_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data = self._read_unsafe()
            settings = dict(data.get("settings", {}))
            if "high_match_threshold" in updates:
                settings["high_match_threshold"] = max(
                    0, min(100, safe_int(updates["high_match_threshold"], HIGH_MATCH_THRESHOLD_DEFAULT))
                )
            if "notification_recipient" in updates:
                settings["notification_recipient"] = str(updates["notification_recipient"]).strip()[:120]
            if "auto_alert_enabled" in updates:
                settings["auto_alert_enabled"] = bool(updates["auto_alert_enabled"])
            data["settings"] = settings
            self._write_unsafe(data)
            return settings

    # --- Jobs ---
    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            data = self._read_unsafe()
            jobs = list(data.get("jobs", []))
            jobs.sort(key=lambda j: j.get("created_at", ""), reverse=True)
            return jobs

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            data = self._read_unsafe()
            return next((j for j in data.get("jobs", []) if j.get("job_id") == job_id), None)

    def save_job(self, job: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data = self._read_unsafe()
            jobs = data.setdefault("jobs", [])
            idx = next((i for i, j in enumerate(jobs) if j.get("job_id") == job["job_id"]), None)
            if idx is None:
                jobs.append(job)
            else:
                jobs[idx] = job
            self._write_unsafe(data)
            return job

    def delete_job(self, job_id: str) -> bool:
        with self._lock:
            data = self._read_unsafe()
            jobs = data.get("jobs", [])
            new_jobs = [j for j in jobs if j.get("job_id") != job_id]
            if len(new_jobs) == len(jobs):
                return False
            data["jobs"] = new_jobs
            self._write_unsafe(data)
            return True

    # --- Candidates ---
    def list_candidates(self, job_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            data = self._read_unsafe()
            items = list(data.get("candidates", []))
            if job_id:
                items = [c for c in items if c.get("job_id") == job_id]
            return items

    def get_candidate(self, candidate_id: str) -> dict[str, Any] | None:
        with self._lock:
            data = self._read_unsafe()
            return next(
                (c for c in data.get("candidates", []) if c.get("candidate_id") == candidate_id),
                None,
            )

    def save_candidate(self, candidate: dict[str, Any], old_job_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            data = self._read_unsafe()
            items = data.setdefault("candidates", [])
            idx = next(
                (i for i, c in enumerate(items) if c.get("candidate_id") == candidate["candidate_id"]),
                None,
            )
            if idx is None:
                items.append(candidate)
            else:
                items[idx] = candidate
            self._write_unsafe(data)
            return candidate

    def delete_candidate(self, candidate_id: str) -> bool:
        with self._lock:
            data = self._read_unsafe()
            items = data.get("candidates", [])
            new_items = [c for c in items if c.get("candidate_id") != candidate_id]
            if len(new_items) == len(items):
                return False
            data["candidates"] = new_items
            self._write_unsafe(data)
            return True

    # --- Notifications ---
    def list_notifications(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            data = self._read_unsafe()
            items = list(data.get("notifications", []))
            items.sort(key=lambda n: n.get("created_at", ""), reverse=True)
            return items[:limit]

    def save_notification(self, event: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            data = self._read_unsafe()
            items = data.setdefault("notifications", [])
            items.insert(0, event)
            # Retain latest 500 local notifications
            data["notifications"] = items[:500]
            self._write_unsafe(data)
            return event

    def delete_notification(self, event_id: str) -> bool:
        with self._lock:
            data = self._read_unsafe()
            items = data.get("notifications", [])
            new_items = [n for n in items if n.get("event_id") != event_id]
            if len(new_items) == len(items):
                return False
            data["notifications"] = new_items
            self._write_unsafe(data)
            return True


class AWSDynamoDBStore:
    """Single-table Amazon DynamoDB backend using Boto3's default credential provider chain.

    Reads AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY from environment (.env) locally,
    or automatically uses the attached IAM Role / EC2 Instance Profile in AWS.
    Uses partition key `email` (String) with namespaced keys:
      - JOB#<job_id>
      - CANDIDATE#<candidate_id>
      - NOTIF#<event_id>
      - SETTINGS#global
    """

    mode = "aws"

    def __init__(self, region: str, table_name: str) -> None:
        if not BOTO3_AVAILABLE:
            raise RuntimeError("boto3 is not installed. Run pip install -r requirements.txt.")
        self.region = region
        self.table_name = table_name
        cfg = BotoConfig(region_name=region, connect_timeout=4, read_timeout=6, retries={"max_attempts": 2})
        self.dynamodb = boto3.resource("dynamodb", region_name=region, config=cfg)
        self.table = self.dynamodb.Table(table_name)

        self._default_settings = {
            "high_match_threshold": HIGH_MATCH_THRESHOLD_DEFAULT,
            "notification_recipient": SNS_TOPIC_ARN or "hiring-alerts@resume-analyzer.local",
            "auto_alert_enabled": True,
        }

    def health_check(self) -> dict[str, Any]:
        """Verify single table reachability via DescribeTable."""
        resp = self.dynamodb.meta.client.describe_table(TableName=self.table_name)
        return {self.table_name: resp["Table"]["TableStatus"]}

    def seed_if_empty(self) -> None:
        """Populate initial demo jobs/candidates/notifications only when table has zero items."""
        existing = self.table.scan(Limit=1).get("Items", [])
        if existing:
            return
        seed = build_seed_data()
        for job in seed.get("jobs", []):
            self.save_job(job)
        for cand in seed.get("candidates", []):
            self.save_candidate(cand)
        for evt in seed.get("notifications", []):
            self.save_notification(evt)
        self.update_settings(seed.get("settings", {}))
        logger.info("Seeded initial Resume Analyzer data into DynamoDB table '%s'.", self.table_name)

    def _scan_by_type(self, entity_type: str) -> list[dict[str, Any]]:
        from boto3.dynamodb.conditions import Attr

        items: list[dict[str, Any]] = []
        kwargs: dict[str, Any] = {"FilterExpression": Attr("entity_type").eq(entity_type)}
        while True:
            resp = self.table.scan(**kwargs)
            items.extend(resp.get("Items", []))
            last_key = resp.get("LastEvaluatedKey")
            if not last_key:
                break
            kwargs["ExclusiveStartKey"] = last_key
        return [from_decimal(item) for item in items]

    def _decode_item(self, item: dict[str, Any]) -> dict[str, Any]:
        cleaned = from_decimal(dict(item))
        cleaned.pop("entity_type", None)
        # Restore candidate's real email address from contact_email
        if "contact_email" in cleaned:
            cleaned["email"] = cleaned.pop("contact_email")
        else:
            cleaned.pop("email", None)
        return cleaned

    # --- Settings ---
    def get_settings(self) -> dict[str, Any]:
        resp = self.table.get_item(Key={"email": "SETTINGS#global"})
        item = resp.get("Item")
        if not item:
            return dict(self._default_settings)
        decoded = self._decode_item(item)
        return {**self._default_settings, **decoded}

    def update_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        current = self.get_settings()
        if "high_match_threshold" in updates:
            current["high_match_threshold"] = max(
                0, min(100, safe_int(updates["high_match_threshold"], HIGH_MATCH_THRESHOLD_DEFAULT))
            )
        if "notification_recipient" in updates:
            current["notification_recipient"] = str(updates["notification_recipient"]).strip()[:120]
        if "auto_alert_enabled" in updates:
            current["auto_alert_enabled"] = bool(updates["auto_alert_enabled"])
        record = {**current, "email": "SETTINGS#global", "entity_type": "settings"}
        self.table.put_item(Item=to_decimal(record))
        return current

    # --- Jobs ---
    def list_jobs(self) -> list[dict[str, Any]]:
        items = [self._decode_item(i) for i in self._scan_by_type("job")]
        items.sort(key=lambda j: j.get("created_at", ""), reverse=True)
        return items

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        resp = self.table.get_item(Key={"email": f"JOB#{job_id}"})
        item = resp.get("Item")
        return self._decode_item(item) if item else None

    def save_job(self, job: dict[str, Any]) -> dict[str, Any]:
        record = {**job, "email": f"JOB#{job['job_id']}", "entity_type": "job"}
        self.table.put_item(Item=to_decimal(record))
        return job

    def delete_job(self, job_id: str) -> bool:
        resp = self.table.delete_item(Key={"email": f"JOB#{job_id}"}, ReturnValues="ALL_OLD")
        return bool(resp.get("Attributes"))

    # --- Candidates ---
    def list_candidates(self, job_id: str | None = None) -> list[dict[str, Any]]:
        items = [self._decode_item(i) for i in self._scan_by_type("candidate")]
        if job_id:
            items = [c for c in items if c.get("job_id") == job_id]
        return items

    def get_candidate(self, candidate_id: str) -> dict[str, Any] | None:
        resp = self.table.get_item(Key={"email": f"CANDIDATE#{candidate_id}"})
        item = resp.get("Item")
        return self._decode_item(item) if item else None

    def save_candidate(self, candidate: dict[str, Any], old_job_id: str | None = None) -> dict[str, Any]:
        record = dict(candidate)
        record["contact_email"] = candidate.get("email", "")
        record["email"] = f"CANDIDATE#{candidate['candidate_id']}"
        record["entity_type"] = "candidate"
        self.table.put_item(Item=to_decimal(record))
        return candidate

    def delete_candidate(self, candidate_id: str) -> bool:
        resp = self.table.delete_item(
            Key={"email": f"CANDIDATE#{candidate_id}"},
            ReturnValues="ALL_OLD",
        )
        return bool(resp.get("Attributes"))

    # --- Notifications ---
    def list_notifications(self, limit: int = 200) -> list[dict[str, Any]]:
        items = [self._decode_item(i) for i in self._scan_by_type("notification")]
        items.sort(key=lambda n: n.get("created_at", ""), reverse=True)
        return items[:limit]

    def save_notification(self, event: dict[str, Any]) -> dict[str, Any]:
        record = {**event, "email": f"NOTIF#{event['event_id']}", "entity_type": "notification"}
        self.table.put_item(Item=to_decimal(record))
        return event

    def delete_notification(self, event_id: str) -> bool:
        resp = self.table.delete_item(
            Key={"email": f"NOTIF#{event_id}"},
            ReturnValues="ALL_OLD",
        )
        return bool(resp.get("Attributes"))


class NotificationDispatcher:
    """Dispatches events to Amazon SNS in AWS mode or simulates locally in Demo mode."""

    def __init__(self, store: LocalDemoStore | AWSDynamoDBStore, topic_arn: str, region: str) -> None:
        self.store = store
        self.topic_arn = topic_arn
        self.region = region
        self._sns_client = None

    def _get_sns_client(self):
        if self._sns_client is None and BOTO3_AVAILABLE:
            cfg = BotoConfig(region_name=self.region, connect_timeout=4, read_timeout=6, retries={"max_attempts": 2})
            self._sns_client = boto3.client("sns", region_name=self.region, config=cfg)
        return self._sns_client

    def publish(
        self,
        event_type: str,
        subject: str,
        message: str,
        candidate_id: str = "",
        job_id: str = "",
        recipient: str = "",
    ) -> dict[str, Any]:
        settings = self.store.get_settings()
        target_recipient = recipient or settings.get("notification_recipient") or "hiring-alerts@resume-analyzer.local"
        safe_subject = f"[Resume Analyzer] {subject}"[:99]  # SNS subject limit is 100 chars

        event: dict[str, Any] = {
            "event_id": new_id("evt"),
            "event_type": event_type,
            "subject": safe_subject,
            "message": message,
            "recipient": self.topic_arn if (self.store.mode == "aws" and self.topic_arn) else target_recipient,
            "candidate_id": candidate_id,
            "job_id": job_id,
            "delivery_mode": "local_simulated",
            "status": "simulated",
            "sns_message_id": f"sim-msg-{uuid.uuid4().hex[:8]}",
            "error_message": "",
            "created_at": utc_now_iso(),
        }

        if self.store.mode == "aws" and self.topic_arn:
            event["delivery_mode"] = "aws_sns"
            try:
                client = self._get_sns_client()
                resp = client.publish(
                    TopicArn=self.topic_arn,
                    Subject=safe_subject,
                    Message=message,
                    MessageAttributes={
                        "event_type": {"DataType": "String", "StringValue": event_type},
                        "job_id": {"DataType": "String", "StringValue": job_id or "none"},
                    },
                )
                event["status"] = "sent"
                event["sns_message_id"] = resp.get("MessageId", "")
                logger.info("Published SNS notification %s (%s)", event["sns_message_id"], event_type)
            except (ClientError, BotoCoreError, NoCredentialsError, PartialCredentialsError) as exc:
                event["status"] = "failed"
                event["sns_message_id"] = ""
                event["error_message"] = str(exc)
                logger.error("SNS publish failed: %s", exc)
        elif self.store.mode == "aws" and not self.topic_arn:
            event["delivery_mode"] = "aws_sns_unconfigured"
            event["status"] = "simulated"
            event["error_message"] = "SNS_TOPIC_ARN not set; logged event without publishing."
            logger.warning("SNS_TOPIC_ARN is not configured in AWS mode; event logged locally.")
        else:
            logger.info("[LOCAL SNS SIMULATED] %s | %s", safe_subject, message)

        try:
            self.store.save_notification(event)
        except Exception as exc:
            logger.error("Failed to persist notification event: %s", exc)
        return event


def initialize_backend() -> tuple[LocalDemoStore | AWSDynamoDBStore, NotificationDispatcher, dict[str, Any]]:
    """Select AWS Mode or Local Demo Mode using Boto3's default credential provider chain."""
    single_table = DYNAMODB_TABLE or "resume-analyzer"
    runtime_info: dict[str, Any] = {
        "configured_mode": APP_MODE_CONFIG,
        "active_mode": "demo",
        "reason": "",
        "region": AWS_REGION,
        "boto3_installed": BOTO3_AVAILABLE,
        "tables": {
            "jobs": single_table,
            "candidates": single_table,
            "notifications": single_table,
        },
        "table_statuses": {},
        "sns_topic_arn": SNS_TOPIC_ARN,
        "sns_configured": bool(SNS_TOPIC_ARN),
        "s3_bucket": S3_BUCKET_NAME,
        "s3_configured": bool(S3_BUCKET_NAME),
        "iam_identity": None,
        "parsers": {"pdf": PYPDF_AVAILABLE, "docx": DOCX_AVAILABLE, "txt": True},
    }

    if APP_MODE_CONFIG == "demo":
        store = LocalDemoStore(DEMO_DATA_FILE)
        runtime_info["reason"] = "Running in Local Demo Mode (APP_MODE=demo). Data persisted in instance/demo_data.json."
        return store, NotificationDispatcher(store, SNS_TOPIC_ARN, AWS_REGION), runtime_info

    if APP_MODE_CONFIG in {"aws", "auto"} and BOTO3_AVAILABLE:
        try:
            aws_store = AWSDynamoDBStore(region=AWS_REGION, table_name=single_table)
            table_statuses = aws_store.health_check()
            aws_store.seed_if_empty()
            runtime_info["active_mode"] = "aws"
            runtime_info["table_statuses"] = table_statuses
            sns_note = "Amazon SNS enabled." if SNS_TOPIC_ARN else "Amazon SNS optional/not configured (alerts saved to DynamoDB)."
            runtime_info["reason"] = f"Connected to Amazon DynamoDB table '{single_table}' in {AWS_REGION}. {sns_note}"
            try:
                sts = boto3.client("sts", region_name=AWS_REGION)
                ident = sts.get_caller_identity()
                runtime_info["iam_identity"] = {
                    "account": ident.get("Account", ""),
                    "arn": ident.get("Arn", ""),
                }
            except Exception:
                runtime_info["iam_identity"] = None
            return aws_store, NotificationDispatcher(aws_store, SNS_TOPIC_ARN, AWS_REGION), runtime_info
        except (NoCredentialsError, PartialCredentialsError):
            msg = "No AWS IAM credentials or EC2 instance profile detected."
        except ClientError as exc:
            err = exc.response.get("Error", {})
            msg = f"AWS DynamoDB check failed ({err.get('Code', 'ClientError')}): {err.get('Message', str(exc))}"
        except Exception as exc:
            msg = f"AWS initialization unavailable: {exc}"

        if APP_MODE_CONFIG == "aws":
            logger.error("APP_MODE=aws requested but failed: %s", msg)
            raise RuntimeError(f"Failed to start in strict AWS mode: {msg}")
        runtime_info["reason"] = f"Local Demo Mode active (fallback from auto): {msg}"
        logger.info("%s Falling back to Local Demo Mode.", msg)

    elif not BOTO3_AVAILABLE:
        runtime_info["reason"] = "Local Demo Mode active (boto3 not installed)."

    store = LocalDemoStore(DEMO_DATA_FILE)
    return store, NotificationDispatcher(store, SNS_TOPIC_ARN, AWS_REGION), runtime_info


# =============================================================================
# Flask Application Initialization
# =============================================================================

app = Flask(__name__, instance_path=str(INSTANCE_DIR))
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-local-resume-analyzer-secret-change-in-prod")
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024
app.config["JSON_SORT_KEYS"] = False

STORE, NOTIFIER, RUNTIME_INFO = initialize_backend()


@app.after_request
def apply_cors_headers(response: Response) -> Response:
    """Apply safe CORS headers when ALLOWED_ORIGINS is configured for split frontend/backend hosting."""
    origin = request.headers.get("Origin", "")
    if origin and ALLOWED_ORIGINS and (origin in ALLOWED_ORIGINS or "*" in ALLOWED_ORIGINS):
        response.headers["Access-Control-Allow-Origin"] = origin if "*" not in ALLOWED_ORIGINS else "*"
        response.headers["Vary"] = "Origin"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
    return response


@app.context_processor
def inject_global_context() -> dict[str, Any]:
    return {
        "app_name": "Resume Analyzer",
        "active_mode": RUNTIME_INFO["active_mode"],
        "aws_region": RUNTIME_INFO["region"],
        "sns_configured": RUNTIME_INFO["sns_configured"],
    }


def handle_store_error(exc: Exception) -> tuple[Response, int]:
    """Return clean, actionable JSON error responses for AWS permissions or service errors."""
    if isinstance(exc, ClientError):
        err = exc.response.get("Error", {})
        code = err.get("Code", "AWSClientError")
        msg = err.get("Message", str(exc))
        status_code = 403 if code in {"AccessDeniedException", "AccessDenied", "UnauthorizedOperation"} else 502
        logger.error("AWS ClientError [%s]: %s", code, msg)
        return jsonify({"error": f"AWS service error ({code}): {msg}"}), status_code
    if isinstance(exc, (NoCredentialsError, PartialCredentialsError)):
        return jsonify({"error": "AWS IAM role or instance profile credentials unavailable."}), 503
    logger.exception("Unhandled application error: %s", exc)
    return jsonify({"error": "Internal server error. Please check server logs."}), 500


@app.errorhandler(413)
def file_too_large(_err):
    return jsonify({"error": f"Upload exceeds maximum allowed size of {MAX_UPLOAD_MB} MB."}), 413


@app.errorhandler(404)
def not_found(_err):
    if request.path.startswith("/api/"):
        return jsonify({"error": "API endpoint not found."}), 404
    return render_template("index.html", page_error="Page not found."), 404


# =============================================================================
# Filtering & Enriching Helpers
# =============================================================================


def enrich_candidate(candidate: dict[str, Any], jobs_map: dict[str, dict[str, Any]]) -> dict[str, Any]:
    item = dict(candidate)
    job = jobs_map.get(item.get("job_id", ""))
    item["job_title"] = job["title"] if job else "Unassigned / Deleted Role"
    item["job_department"] = job.get("department", "") if job else ""
    item["overall_score"] = safe_float((item.get("scores") or {}).get("overall", 0))
    return item


def filter_and_sort_candidates(
    candidates: list[dict[str, Any]],
    args: dict[str, str],
) -> list[dict[str, Any]]:
    search = args.get("search", "").strip().lower()
    job_id = args.get("job_id", "").strip()
    status = args.get("status", "").strip()
    education = args.get("education", "").strip()
    skill_filter = args.get("skill", "").strip().lower()
    min_score = safe_float(args.get("min_score", 0), 0.0)
    max_score = safe_float(args.get("max_score", 100), 100.0)
    min_exp = safe_float(args.get("min_exp", 0), 0.0)
    sort_by = args.get("sort", "score").strip().lower()
    order = args.get("order", "desc").strip().lower()

    filtered: list[dict[str, Any]] = []
    for c in candidates:
        score = safe_float((c.get("scores") or {}).get("overall", 0))
        if job_id and job_id != "all" and c.get("job_id") != job_id:
            continue
        if status and status != "all" and c.get("status") != status:
            continue
        if score < min_score or score > max_score:
            continue
        if safe_float(c.get("years_experience", 0)) < min_exp:
            continue
        if education and education != "all":
            if EDUCATION_RANK.get(c.get("education_level", "None"), 0) < EDUCATION_RANK.get(education, 0):
                continue
        if skill_filter:
            req_tokens = [s.strip() for s in skill_filter.split(",") if s.strip()]
            cand_skills = {s.lower() for s in c.get("skills", [])}
            if not all(any(rt in cs for cs in cand_skills) for rt in req_tokens):
                continue
        if search:
            haystack = " ".join(
                [
                    c.get("name", ""),
                    c.get("email", ""),
                    c.get("location", ""),
                    c.get("job_title", ""),
                    c.get("fit_label", ""),
                    " ".join(c.get("skills", [])),
                    c.get("summary", ""),
                ]
            ).lower()
            if search not in haystack:
                continue
        filtered.append(c)

    reverse = order != "asc"
    if sort_by == "name":
        filtered.sort(key=lambda x: x.get("name", "").lower(), reverse=reverse)
    elif sort_by == "experience":
        filtered.sort(key=lambda x: safe_float(x.get("years_experience", 0)), reverse=reverse)
    elif sort_by == "date":
        filtered.sort(key=lambda x: x.get("created_at", ""), reverse=reverse)
    elif sort_by == "skills":
        filtered.sort(key=lambda x: safe_float((x.get("scores") or {}).get("skills", 0)), reverse=reverse)
    else:
        filtered.sort(
            key=lambda x: (
                safe_float((x.get("scores") or {}).get("overall", 0)),
                safe_float((x.get("scores") or {}).get("skills", 0)),
            ),
            reverse=reverse,
        )
    return filtered


def validate_job_payload(payload: dict[str, Any], is_update: bool = False) -> tuple[dict[str, Any], str | None]:
    title = str(payload.get("title", "")).strip()
    description = str(payload.get("description", "")).strip()
    if not is_update or "title" in payload:
        if len(title) < 3:
            return {}, "Job title must be at least 3 characters."
    if not is_update or "description" in payload:
        if len(description) < 20:
            return {}, "Job description must be at least 20 characters for accurate AI matching."

    raw_weights = payload.get("weights") or DEFAULT_WEIGHTS
    weights = {
        "skills": max(0, min(100, safe_int(raw_weights.get("skills", 40), 40))),
        "semantic": max(0, min(100, safe_int(raw_weights.get("semantic", 25), 25))),
        "experience": max(0, min(100, safe_int(raw_weights.get("experience", 20), 20))),
        "education": max(0, min(100, safe_int(raw_weights.get("education", 15), 15))),
    }
    if sum(weights.values()) == 0:
        return {}, "Scoring weights must sum to more than 0%."

    edu = str(payload.get("education_level", "Bachelor")).strip()
    if edu not in EDUCATION_LEVELS:
        edu = "Bachelor"

    status = str(payload.get("status", "Open")).strip()
    if status not in {"Open", "Paused", "Closed"}:
        status = "Open"

    cleaned = {
        "title": title[:120],
        "department": str(payload.get("department", "Engineering")).strip()[:80] or "Engineering",
        "location": str(payload.get("location", "Remote")).strip()[:100] or "Remote",
        "employment_type": str(payload.get("employment_type", "Full-Time")).strip()[:40] or "Full-Time",
        "salary_range": str(payload.get("salary_range", "")).strip()[:60],
        "description": description[:8000],
        "required_skills": normalize_skill_list(payload.get("required_skills", [])),
        "preferred_skills": normalize_skill_list(payload.get("preferred_skills", [])),
        "min_experience": max(0.0, min(30.0, safe_float(payload.get("min_experience", 0), 0.0))),
        "education_level": edu,
        "weights": weights,
        "status": status,
    }
    return cleaned, None


def upload_resume_to_s3(
    file_bytes: bytes,
    filename: str,
    candidate_id: str,
    file_type: str,
) -> tuple[str, str]:
    """Upload raw resume bytes to Amazon S3 and return (s3_key, s3_url)."""
    if not S3_BUCKET_NAME or not BOTO3_AVAILABLE or not file_bytes:
        return "", ""
    if RUNTIME_INFO.get("active_mode") != "aws":
        return "", ""

    content_types = {
        "pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "txt": "text/plain; charset=utf-8",
        "md": "text/markdown; charset=utf-8",
    }
    safe_name = secure_filename(filename) or f"resume.{file_type or 'bin'}"
    s3_key = f"resumes/{candidate_id}/{safe_name}"
    content_type = content_types.get(file_type.lower(), "application/octet-stream")

    try:
        cfg = BotoConfig(
            region_name=AWS_REGION,
            connect_timeout=5,
            read_timeout=15,
            retries={"max_attempts": 2},
        )
        s3_client = boto3.client("s3", region_name=AWS_REGION, config=cfg)
        s3_client.put_object(
            Bucket=S3_BUCKET_NAME,
            Key=s3_key,
            Body=file_bytes,
            ContentType=content_type,
        )
        s3_url = f"https://{S3_BUCKET_NAME}.s3.{AWS_REGION}.amazonaws.com/{s3_key}"
        logger.info("Uploaded resume to S3: s3://%s/%s", S3_BUCKET_NAME, s3_key)
        return s3_key, s3_url
    except Exception as exc:
        logger.error("Failed to upload '%s' to S3 bucket '%s': %s", safe_name, S3_BUCKET_NAME, exc)
        return "", ""


def create_candidate_record(
    job: dict[str, Any],
    resume_text: str,
    filename: str = "pasted_resume.txt",
    file_type: str = "txt",
    name_override: str = "",
    email_override: str = "",
    file_bytes: bytes | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    analysis = evaluate_candidate_for_job(resume_text, job, filename=filename)
    now = utc_now_iso()
    candidate_id = new_id("cand")

    s3_key, s3_url = "", ""
    if file_bytes and file_type.lower() in {"pdf", "docx"}:
        s3_key, s3_url = upload_resume_to_s3(file_bytes, filename, candidate_id, file_type)

    candidate = {
        "candidate_id": candidate_id,
        "job_id": job["job_id"],
        "name": name_override.strip()[:100] if name_override.strip() else analysis["contact"]["name"],
        "email": email_override.strip()[:120] if email_override.strip() else analysis["contact"]["email"],
        "phone": analysis["contact"]["phone"],
        "location": analysis["contact"]["location"],
        "linkedin": analysis["contact"]["linkedin"],
        "github": analysis["contact"]["github"],
        "filename": filename[:150],
        "file_type": file_type,
        "s3_bucket": S3_BUCKET_NAME if s3_key else "",
        "s3_key": s3_key,
        "s3_url": s3_url,
        "resume_text": resume_text[:60000],
        "summary": analysis["summary"],
        "years_experience": analysis["years_experience"],
        "education_level": analysis["education_level"],
        "skills": analysis["skills"],
        "matched_required": analysis["matched_required"],
        "missing_required": analysis["missing_required"],
        "matched_preferred": analysis["matched_preferred"],
        "missing_preferred": analysis["missing_preferred"],
        "scores": analysis["scores"],
        "fit_label": analysis["fit_label"],
        "strengths": analysis["strengths"],
        "gaps": analysis["gaps"],
        "recommended_sections": analysis["recommended_sections"],
        "suggestions": analysis["suggestions"],
        "status": "New",
        "interview_date": "",
        "notes": [],
        "created_at": now,
        "updated_at": now,
    }
    STORE.save_candidate(candidate)

    notification_event = None
    settings = STORE.get_settings()
    threshold = safe_float(settings.get("high_match_threshold", HIGH_MATCH_THRESHOLD_DEFAULT))
    overall = safe_float(candidate["scores"]["overall"])
    if settings.get("auto_alert_enabled", True) and overall >= threshold:
        notification_event = NOTIFIER.publish(
            event_type="high_match_alert",
            subject=f"Strong Match Alert: {candidate['name']} ({overall:.1f}%)",
            message=(
                f"{candidate['name']} scored {overall:.1f}% ({candidate['fit_label']}) for "
                f"'{job['title']}'. Matched {len(candidate['matched_required'])}/{len(job.get('required_skills', []))} "
                f"required skills with {candidate['years_experience']:g} yrs estimated experience."
            ),
            candidate_id=candidate["candidate_id"],
            job_id=job["job_id"],
        )
    return candidate, notification_event


# =============================================================================
# HTML Page Routes
# =============================================================================


@app.route("/")
def page_dashboard():
    return render_template("index.html")


@app.route("/login")
def page_login():
    return render_template("login.html")


@app.route("/signup")
def page_signup():
    return render_template("signup.html")


@app.route("/dashboard")
def page_user_dashboard():
    return render_template("dashboard.html")


@app.route("/jobs")
def page_jobs():
    return render_template("jobs.html")


@app.route("/analyze")
def page_analyze():
    selected_job_id = request.args.get("job_id", "")
    return render_template("analyze.html", selected_job_id=selected_job_id)


@app.route("/candidates")
def page_candidates():
    return render_template("candidates.html")


@app.route("/candidates/<candidate_id>")
def page_candidate_detail(candidate_id: str):
    try:
        candidate = STORE.get_candidate(candidate_id)
        if not candidate:
            abort(404)
        jobs = STORE.list_jobs()
        jobs_map = {j["job_id"]: j for j in jobs}
        job = jobs_map.get(candidate["job_id"])
        highlighted = highlight_resume_html(
            candidate.get("resume_text", ""),
            list(candidate.get("matched_required", [])) + list(candidate.get("matched_preferred", [])),
        )
        return render_template(
            "candidate_detail.html",
            candidate=enrich_candidate(candidate, jobs_map),
            job=job,
            jobs=jobs,
            highlighted_resume=highlighted,
            valid_statuses=VALID_STATUSES,
        )
    except Exception as exc:
        if hasattr(exc, "code") and exc.code == 404:
            abort(404)
        logger.exception("Error loading candidate detail: %s", exc)
        return render_template("index.html", page_error="Could not load candidate details."), 500


@app.route("/compare")
def page_compare():
    return render_template("compare.html")


@app.route("/notifications")
def page_notifications():
    return render_template("notifications.html")


# =============================================================================
# REST API Routes
# =============================================================================


@app.route("/api/health", methods=["GET"])
def api_health():
    return jsonify(
        {
            "status": "ok",
            "mode": RUNTIME_INFO["active_mode"],
            "timestamp": utc_now_iso(),
        }
    )


@app.route("/api/firebase-config", methods=["GET"])
def api_firebase_config():
    """Return public Firebase Web App config from environment variables (never hardcoded)."""
    def _cfg_val(vite_key: str, plain_key: str) -> str:
        return (os.getenv(vite_key) or os.getenv(plain_key) or "").strip()

    key_map = {
        "apiKey": ("VITE_FIREBASE_API_KEY", "FIREBASE_API_KEY"),
        "authDomain": ("VITE_FIREBASE_AUTH_DOMAIN", "FIREBASE_AUTH_DOMAIN"),
        "projectId": ("VITE_FIREBASE_PROJECT_ID", "FIREBASE_PROJECT_ID"),
        "storageBucket": ("VITE_FIREBASE_STORAGE_BUCKET", "FIREBASE_STORAGE_BUCKET"),
        "messagingSenderId": ("VITE_FIREBASE_MESSAGING_SENDER_ID", "FIREBASE_MESSAGING_SENDER_ID"),
        "appId": ("VITE_FIREBASE_APP_ID", "FIREBASE_APP_ID"),
    }
    config = {field: _cfg_val(vkey, pkey) for field, (vkey, pkey) in key_map.items()}
    missing = [vkey for field, (vkey, _pkey) in key_map.items() if not config[field]]
    return jsonify(
        {
            "configured": len(missing) == 0,
            "missing_keys": missing,
            "config": config if len(missing) == 0 else None,
        }
    )


@app.route("/api/aws/status", methods=["GET"])
def api_aws_status():
    try:
        demo_location = str(DEMO_DATA_FILE.relative_to(BASE_DIR))
    except ValueError:
        demo_location = str(DEMO_DATA_FILE)
    return jsonify(
        {
            **RUNTIME_INFO,
            "settings": STORE.get_settings(),
            "storage_location": demo_location
            if RUNTIME_INFO["active_mode"] == "demo"
            else f"DynamoDB ({AWS_REGION})",
        }
    )


@app.route("/api/skills/catalog", methods=["GET"])
def api_skills_catalog():
    return jsonify({"skills": sorted(SKILL_TAXONOMY.keys())})


@app.route("/api/settings", methods=["GET", "PUT"])
def api_settings():
    try:
        if request.method == "GET":
            return jsonify(STORE.get_settings())
        payload = request.get_json(silent=True) or {}
        updated = STORE.update_settings(payload)
        return jsonify({"message": "Settings updated successfully.", "settings": updated})
    except Exception as exc:
        return handle_store_error(exc)


@app.route("/api/dashboard", methods=["GET"])
def api_dashboard():
    try:
        jobs = STORE.list_jobs()
        jobs_map = {j["job_id"]: j for j in jobs}
        candidates = [enrich_candidate(c, jobs_map) for c in STORE.list_candidates()]
        notifications = STORE.list_notifications(limit=8)

        total_candidates = len(candidates)
        open_jobs = sum(1 for j in jobs if j.get("status") == "Open")
        avg_score = (
            round(sum(c["overall_score"] for c in candidates) / total_candidates, 1)
            if total_candidates
            else 0.0
        )
        strong_matches = sum(1 for c in candidates if c["overall_score"] >= 80)
        shortlisted_plus = sum(
            1 for c in candidates if c.get("status") in {"Shortlisted", "Interview", "Offer"}
        )

        # Pipeline counts
        pipeline = {st: 0 for st in VALID_STATUSES}
        for c in candidates:
            st = c.get("status", "New")
            pipeline[st] = pipeline.get(st, 0) + 1

        # Score distribution buckets
        buckets = [
            {"label": "0-39", "count": 0, "min": 0, "max": 39.99},
            {"label": "40-59", "count": 0, "min": 40, "max": 59.99},
            {"label": "60-79", "count": 0, "min": 60, "max": 79.99},
            {"label": "80-100", "count": 0, "min": 80, "max": 100.1},
        ]
        for c in candidates:
            s = c["overall_score"]
            for b in buckets:
                if b["min"] <= s <= b["max"]:
                    b["count"] += 1
                    break

        # Top candidates
        top_candidates = sorted(candidates, key=lambda x: x["overall_score"], reverse=True)[:6]

        # Job summary stats
        job_stats = []
        for j in jobs:
            j_cands = [c for c in candidates if c.get("job_id") == j["job_id"]]
            j_avg = (
                round(sum(c["overall_score"] for c in j_cands) / len(j_cands), 1)
                if j_cands
                else 0.0
            )
            job_stats.append(
                {
                    "job_id": j["job_id"],
                    "title": j["title"],
                    "department": j.get("department", ""),
                    "location": j.get("location", ""),
                    "status": j.get("status", "Open"),
                    "candidate_count": len(j_cands),
                    "avg_score": j_avg,
                    "shortlisted_count": sum(
                        1 for c in j_cands if c.get("status") in {"Shortlisted", "Interview", "Offer"}
                    ),
                }
            )

        # Most common skills detected
        skill_counter: Counter[str] = Counter()
        for c in candidates:
            for s in c.get("skills", []):
                skill_counter[s] += 1
        top_skills = [{"skill": k, "count": v} for k, v in skill_counter.most_common(10)]

        return jsonify(
            {
                "kpis": {
                    "total_candidates": total_candidates,
                    "total_jobs": len(jobs),
                    "open_jobs": open_jobs,
                    "avg_score": avg_score,
                    "strong_matches": strong_matches,
                    "shortlisted_plus": shortlisted_plus,
                    "total_notifications": len(STORE.list_notifications(limit=500)),
                },
                "pipeline": pipeline,
                "score_distribution": [{"label": b["label"], "count": b["count"]} for b in buckets],
                "top_candidates": [
                    {
                        "candidate_id": c["candidate_id"],
                        "name": c["name"],
                        "job_id": c["job_id"],
                        "job_title": c["job_title"],
                        "overall_score": c["overall_score"],
                        "fit_label": c["fit_label"],
                        "status": c["status"],
                        "years_experience": c["years_experience"],
                        "matched_required_count": len(c.get("matched_required", [])),
                        "total_required_count": len(c.get("matched_required", []))
                        + len(c.get("missing_required", [])),
                    }
                    for c in top_candidates
                ],
                "jobs": job_stats,
                "top_skills": top_skills,
                "recent_notifications": notifications,
                "mode": RUNTIME_INFO["active_mode"],
                "settings": STORE.get_settings(),
            }
        )
    except Exception as exc:
        return handle_store_error(exc)


# --- Jobs CRUD ---


@app.route("/api/jobs", methods=["GET", "POST"])
def api_jobs():
    try:
        if request.method == "GET":
            jobs = STORE.list_jobs()
            candidates = STORE.list_candidates()
            by_job: dict[str, list[dict[str, Any]]] = {}
            for c in candidates:
                by_job.setdefault(c.get("job_id", ""), []).append(c)
            enriched = []
            for j in jobs:
                jc = by_job.get(j["job_id"], [])
                avg = (
                    round(sum(safe_float((c.get("scores") or {}).get("overall", 0)) for c in jc) / len(jc), 1)
                    if jc
                    else 0.0
                )
                enriched.append(
                    {
                        **j,
                        "candidate_count": len(jc),
                        "avg_score": avg,
                        "shortlisted_count": sum(
                            1 for c in jc if c.get("status") in {"Shortlisted", "Interview", "Offer"}
                        ),
                    }
                )
            return jsonify({"jobs": enriched})

        payload = request.get_json(silent=True) or {}
        cleaned, err = validate_job_payload(payload, is_update=False)
        if err:
            return jsonify({"error": err}), 400
        now = utc_now_iso()
        job = {
            "job_id": new_id("job"),
            **cleaned,
            "created_at": now,
            "updated_at": now,
        }
        STORE.save_job(job)
        NOTIFIER.publish(
            event_type="job_created",
            subject=f"New Job Published: {job['title']}",
            message=(
                f"Job '{job['title']}' ({job['department']}, {job['location']}) is now {job['status']}. "
                f"Required skills: {', '.join(job['required_skills']) or 'None specified'}."
            ),
            job_id=job["job_id"],
        )
        return jsonify({"message": "Job created successfully.", "job": job}), 201
    except Exception as exc:
        return handle_store_error(exc)


@app.route("/api/jobs/<job_id>", methods=["GET", "PUT", "DELETE"])
def api_job_detail(job_id: str):
    try:
        existing = STORE.get_job(job_id)
        if not existing:
            return jsonify({"error": "Job not found."}), 404

        if request.method == "GET":
            return jsonify({"job": existing})

        if request.method == "PUT":
            payload = request.get_json(silent=True) or {}
            merged = {**existing, **payload}
            cleaned, err = validate_job_payload(merged, is_update=True)
            if err:
                return jsonify({"error": err}), 400
            updated = {**existing, **cleaned, "updated_at": utc_now_iso()}
            STORE.save_job(updated)

            # Re-score existing candidates for this job if criteria/weights changed
            rescore_count = 0
            if payload.get("rescore_candidates", True):
                for cand in STORE.list_candidates(job_id=job_id):
                    analysis = evaluate_candidate_for_job(
                        cand.get("resume_text", ""), updated, filename=cand.get("filename", "")
                    )
                    cand.update(
                        {
                            "years_experience": analysis["years_experience"],
                            "education_level": analysis["education_level"],
                            "skills": analysis["skills"],
                            "matched_required": analysis["matched_required"],
                            "missing_required": analysis["missing_required"],
                            "matched_preferred": analysis["matched_preferred"],
                            "missing_preferred": analysis["missing_preferred"],
                            "scores": analysis["scores"],
                            "fit_label": analysis["fit_label"],
                            "strengths": analysis["strengths"],
                            "gaps": analysis["gaps"],
                            "summary": analysis["summary"],
                            "updated_at": utc_now_iso(),
                        }
                    )
                    STORE.save_candidate(cand, old_job_id=job_id)
                    rescore_count += 1

            return jsonify(
                {
                    "message": f"Job updated successfully. Re-scored {rescore_count} candidate(s).",
                    "job": updated,
                    "rescored_count": rescore_count,
                }
            )

        deleted = STORE.delete_job(job_id)
        if not deleted:
            return jsonify({"error": "Job could not be deleted."}), 404
        return jsonify({"message": "Job deleted successfully.", "job_id": job_id})
    except Exception as exc:
        return handle_store_error(exc)


# --- Resume Analysis & Upload ---


@app.route("/api/analyze/preview", methods=["POST"])
def api_analyze_preview():
    try:
        payload = request.get_json(silent=True) or {}
        job_id = str(payload.get("job_id", "")).strip()
        resume_text = str(payload.get("resume_text", "")).strip()
        if not job_id:
            return jsonify({"error": "Please select a target job."}), 400
        if len(resume_text) < 30:
            return jsonify({"error": "Resume text must be at least 30 characters."}), 400
        job = STORE.get_job(job_id)
        if not job:
            return jsonify({"error": "Selected job not found."}), 404
        analysis = evaluate_candidate_for_job(resume_text, job)
        return jsonify({"analysis": analysis, "job_title": job["title"]})
    except Exception as exc:
        return handle_store_error(exc)


@app.route("/api/analyze", methods=["POST"])
def api_analyze():
    try:
        created: list[dict[str, Any]] = []
        alerts: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []

        if request.content_type and "multipart/form-data" in request.content_type:
            job_id = str(request.form.get("job_id", "")).strip()
            name_override = str(request.form.get("name", "")).strip()
            email_override = str(request.form.get("email", "")).strip()
            pasted_text = str(request.form.get("resume_text", "")).strip()
            files = request.files.getlist("resumes")

            if not job_id:
                return jsonify({"error": "Please select a target job description."}), 400
            job = STORE.get_job(job_id)
            if not job:
                return jsonify({"error": "Selected job description does not exist."}), 404

            valid_files = [f for f in files if f and f.filename]
            if not valid_files and not pasted_text:
                return jsonify({"error": "Upload at least one resume file (PDF, DOCX, TXT) or paste resume text."}), 400

            for f in valid_files:
                fname = secure_filename(f.filename) or "resume.txt"
                try:
                    raw_bytes = f.read()
                    f.stream.seek(0)
                    text, ext = extract_resume_text_from_file(f)
                    cand, alert = create_candidate_record(
                        job=job,
                        resume_text=text,
                        filename=fname,
                        file_type=ext,
                        name_override=name_override if len(valid_files) == 1 else "",
                        email_override=email_override if len(valid_files) == 1 else "",
                        file_bytes=raw_bytes,
                    )
                    created.append({**cand, "job_title": job["title"]})
                    if alert:
                        alerts.append(alert)
                except Exception as exc:
                    errors.append({"file": fname, "error": str(exc)})

            if pasted_text:
                if len(pasted_text) < 30:
                    errors.append({"file": "pasted_resume.txt", "error": "Pasted resume text is too short (min 30 chars)."})
                else:
                    cand, alert = create_candidate_record(
                        job=job,
                        resume_text=pasted_text,
                        filename="pasted_resume.txt",
                        file_type="txt",
                        name_override=name_override,
                        email_override=email_override,
                    )
                    created.append({**cand, "job_title": job["title"]})
                    if alert:
                        alerts.append(alert)
        else:
            payload = request.get_json(silent=True) or {}
            job_id = str(payload.get("job_id", "")).strip()
            resume_text = str(payload.get("resume_text", "")).strip()
            name_override = str(payload.get("name", "")).strip()
            email_override = str(payload.get("email", "")).strip()
            filename = str(payload.get("filename", "pasted_resume.txt")).strip() or "pasted_resume.txt"

            if not job_id:
                return jsonify({"error": "Please select a target job description."}), 400
            job = STORE.get_job(job_id)
            if not job:
                return jsonify({"error": "Selected job description does not exist."}), 404
            if len(resume_text) < 30:
                return jsonify({"error": "Resume text must be at least 30 characters."}), 400

            cand, alert = create_candidate_record(
                job=job,
                resume_text=resume_text,
                filename=secure_filename(filename) or "pasted_resume.txt",
                file_type="txt",
                name_override=name_override,
                email_override=email_override,
            )
            created.append({**cand, "job_title": job["title"]})
            if alert:
                alerts.append(alert)

        if not created and errors:
            return jsonify({"error": errors[0]["error"], "errors": errors}), 400

        created.sort(key=lambda x: safe_float((x.get("scores") or {}).get("overall", 0)), reverse=True)
        return (
            jsonify(
                {
                    "message": f"Analyzed and ranked {len(created)} resume(s).",
                    "candidates": created,
                    "alerts_triggered": len(alerts),
                    "alerts": alerts,
                    "errors": errors,
                }
            ),
            201,
        )
    except Exception as exc:
        return handle_store_error(exc)


# --- Candidates CRUD, Filtering, Export, Notes, Re-Score ---


@app.route("/api/candidates", methods=["GET"])
def api_candidates():
    try:
        jobs = STORE.list_jobs()
        jobs_map = {j["job_id"]: j for j in jobs}
        all_candidates = [enrich_candidate(c, jobs_map) for c in STORE.list_candidates()]
        filtered = filter_and_sort_candidates(all_candidates, request.args)
        # Collect available skills across all candidates for filter dropdown/chips
        available_skills = sorted({s for c in all_candidates for s in c.get("skills", [])})
        return jsonify(
            {
                "total": len(all_candidates),
                "count": len(filtered),
                "candidates": filtered,
                "available_skills": available_skills,
            }
        )
    except Exception as exc:
        return handle_store_error(exc)


@app.route("/api/candidates/export", methods=["GET"])
def api_candidates_export():
    try:
        jobs_map = {j["job_id"]: j for j in STORE.list_jobs()}
        all_candidates = [enrich_candidate(c, jobs_map) for c in STORE.list_candidates()]
        filtered = filter_and_sort_candidates(all_candidates, request.args)

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "Candidate ID",
                "Name",
                "Email",
                "Phone",
                "Location",
                "Job Title",
                "Overall Score",
                "Skills Score",
                "Semantic Score",
                "Experience Score",
                "Education/Quality Score",
                "Fit Label",
                "Status",
                "Years Experience",
                "Education",
                "Matched Required Skills",
                "Missing Required Skills",
                "Interview Date",
                "Added At",
            ]
        )
        for c in filtered:
            sc = c.get("scores") or {}
            writer.writerow(
                [
                    c.get("candidate_id", ""),
                    c.get("name", ""),
                    c.get("email", ""),
                    c.get("phone", ""),
                    c.get("location", ""),
                    c.get("job_title", ""),
                    sc.get("overall", 0),
                    sc.get("skills", 0),
                    sc.get("semantic", 0),
                    sc.get("experience", 0),
                    sc.get("edu_quality", 0),
                    c.get("fit_label", ""),
                    c.get("status", ""),
                    c.get("years_experience", 0),
                    c.get("education_level", ""),
                    "; ".join(c.get("matched_required", [])),
                    "; ".join(c.get("missing_required", [])),
                    c.get("interview_date", ""),
                    c.get("created_at", ""),
                ]
            )
        csv_data = buf.getvalue()
        return Response(
            csv_data,
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=resume_analyzer_candidates.csv"},
        )
    except Exception as exc:
        return handle_store_error(exc)


@app.route("/api/candidates/bulk", methods=["POST"])
def api_candidates_bulk():
    try:
        payload = request.get_json(silent=True) or {}
        ids = payload.get("candidate_ids", [])
        action = str(payload.get("action", "")).strip()
        if not isinstance(ids, list) or not ids:
            return jsonify({"error": "Select at least one candidate."}), 400
        status_map = {
            "shortlist": "Shortlisted",
            "interview": "Interview",
            "offer": "Offer",
            "reject": "Rejected",
            "new": "New",
        }
        updated_count = 0
        deleted_count = 0

        if action == "delete":
            for cid in ids:
                if STORE.delete_candidate(str(cid)):
                    deleted_count += 1
            return jsonify({"message": f"Deleted {deleted_count} candidate(s).", "count": deleted_count})

        new_status = status_map.get(action)
        if not new_status:
            return jsonify({"error": "Invalid bulk action."}), 400

        updated_names: list[str] = []
        for cid in ids:
            cand = STORE.get_candidate(str(cid))
            if not cand:
                continue
            cand["status"] = new_status
            cand["updated_at"] = utc_now_iso()
            STORE.save_candidate(cand, old_job_id=cand["job_id"])
            updated_names.append(cand["name"])
            updated_count += 1

        if updated_count > 0:
            NOTIFIER.publish(
                event_type="bulk_status_change",
                subject=f"Bulk Update: {updated_count} candidate(s) -> {new_status}",
                message=f"Updated {updated_count} candidate(s) to '{new_status}': {', '.join(updated_names[:10])}.",
            )
        return jsonify({"message": f"Updated {updated_count} candidate(s) to {new_status}.", "count": updated_count})
    except Exception as exc:
        return handle_store_error(exc)


@app.route("/api/candidates/<candidate_id>", methods=["GET", "PUT", "DELETE"])
def api_candidate_detail(candidate_id: str):
    try:
        existing = STORE.get_candidate(candidate_id)
        if not existing:
            return jsonify({"error": "Candidate not found."}), 404

        jobs_map = {j["job_id"]: j for j in STORE.list_jobs()}

        if request.method == "GET":
            notifs = [
                n
                for n in STORE.list_notifications(limit=200)
                if n.get("candidate_id") == candidate_id
            ]
            return jsonify(
                {
                    "candidate": enrich_candidate(existing, jobs_map),
                    "notifications": notifs,
                }
            )

        if request.method == "PUT":
            payload = request.get_json(silent=True) or {}
            old_status = existing.get("status", "New")
            updated = dict(existing)

            if "status" in payload:
                new_status = str(payload["status"]).strip()
                if new_status not in VALID_STATUSES:
                    return jsonify({"error": f"Invalid status. Allowed: {', '.join(VALID_STATUSES)}."}), 400
                updated["status"] = new_status
            if "interview_date" in payload:
                updated["interview_date"] = str(payload["interview_date"]).strip()[:60]
            if "name" in payload and str(payload["name"]).strip():
                updated["name"] = str(payload["name"]).strip()[:100]
            if "email" in payload:
                updated["email"] = str(payload["email"]).strip()[:120]
            if "phone" in payload:
                updated["phone"] = str(payload["phone"]).strip()[:40]
            if "location" in payload:
                updated["location"] = str(payload["location"]).strip()[:100]
            updated["updated_at"] = utc_now_iso()

            STORE.save_candidate(updated, old_job_id=existing["job_id"])

            alert = None
            if updated["status"] != old_status and payload.get("notify", True):
                job = jobs_map.get(updated["job_id"])
                job_title = job["title"] if job else "assigned role"
                msg = f"Candidate {updated['name']} moved from '{old_status}' to '{updated['status']}' for {job_title}."
                if updated["status"] == "Interview" and updated.get("interview_date"):
                    msg += f" Scheduled interview: {updated['interview_date']}."
                alert = NOTIFIER.publish(
                    event_type="status_change",
                    subject=f"Status Update: {updated['name']} -> {updated['status']}",
                    message=msg,
                    candidate_id=candidate_id,
                    job_id=updated["job_id"],
                )

            return jsonify(
                {
                    "message": "Candidate updated successfully.",
                    "candidate": enrich_candidate(updated, jobs_map),
                    "notification": alert,
                }
            )

        deleted = STORE.delete_candidate(candidate_id)
        if not deleted:
            return jsonify({"error": "Candidate could not be deleted."}), 404
        return jsonify({"message": "Candidate deleted successfully.", "candidate_id": candidate_id})
    except Exception as exc:
        return handle_store_error(exc)


@app.route("/api/candidates/<candidate_id>/notes", methods=["POST"])
def api_add_note(candidate_id: str):
    try:
        cand = STORE.get_candidate(candidate_id)
        if not cand:
            return jsonify({"error": "Candidate not found."}), 404
        payload = request.get_json(silent=True) or {}
        text = str(payload.get("text", "")).strip()
        author = str(payload.get("author", "Recruiter")).strip()[:60] or "Recruiter"
        if not text:
            return jsonify({"error": "Note text cannot be empty."}), 400
        note = {
            "note_id": new_id("note"),
            "author": author,
            "text": text[:1500],
            "created_at": utc_now_iso(),
        }
        notes = list(cand.get("notes", []))
        notes.insert(0, note)
        cand["notes"] = notes
        cand["updated_at"] = utc_now_iso()
        STORE.save_candidate(cand, old_job_id=cand["job_id"])
        return jsonify({"message": "Note added.", "note": note, "notes": notes}), 201
    except Exception as exc:
        return handle_store_error(exc)


@app.route("/api/candidates/<candidate_id>/notes/<note_id>", methods=["DELETE"])
def api_delete_note(candidate_id: str, note_id: str):
    try:
        cand = STORE.get_candidate(candidate_id)
        if not cand:
            return jsonify({"error": "Candidate not found."}), 404
        notes = [n for n in cand.get("notes", []) if n.get("note_id") != note_id]
        if len(notes) == len(cand.get("notes", [])):
            return jsonify({"error": "Note not found."}), 404
        cand["notes"] = notes
        cand["updated_at"] = utc_now_iso()
        STORE.save_candidate(cand, old_job_id=cand["job_id"])
        return jsonify({"message": "Note deleted.", "notes": notes})
    except Exception as exc:
        return handle_store_error(exc)


@app.route("/api/candidates/<candidate_id>/rescore", methods=["POST"])
def api_rescore_candidate(candidate_id: str):
    try:
        cand = STORE.get_candidate(candidate_id)
        if not cand:
            return jsonify({"error": "Candidate not found."}), 404
        payload = request.get_json(silent=True) or {}
        target_job_id = str(payload.get("job_id", cand["job_id"])).strip()
        reassign = bool(payload.get("reassign", False))
        job = STORE.get_job(target_job_id)
        if not job:
            return jsonify({"error": "Target job not found."}), 404

        analysis = evaluate_candidate_for_job(cand.get("resume_text", ""), job, filename=cand.get("filename", ""))
        if reassign:
            old_job_id = cand["job_id"]
            cand.update(
                {
                    "job_id": target_job_id,
                    "years_experience": analysis["years_experience"],
                    "education_level": analysis["education_level"],
                    "skills": analysis["skills"],
                    "matched_required": analysis["matched_required"],
                    "missing_required": analysis["missing_required"],
                    "matched_preferred": analysis["matched_preferred"],
                    "missing_preferred": analysis["missing_preferred"],
                    "scores": analysis["scores"],
                    "fit_label": analysis["fit_label"],
                    "strengths": analysis["strengths"],
                    "gaps": analysis["gaps"],
                    "summary": analysis["summary"],
                    "updated_at": utc_now_iso(),
                }
            )
            STORE.save_candidate(cand, old_job_id=old_job_id)
        return jsonify(
            {
                "message": (
                    f"Candidate re-assigned and re-scored for {job['title']}."
                    if reassign
                    else f"Preview score computed for {job['title']}."
                ),
                "reassigned": reassign,
                "job_title": job["title"],
                "analysis": analysis,
            }
        )
    except Exception as exc:
        return handle_store_error(exc)


# --- Side-by-Side Candidate Comparison ---


@app.route("/api/compare", methods=["POST"])
def api_compare():
    try:
        payload = request.get_json(silent=True) or {}
        ids = payload.get("candidate_ids", [])
        job_id = str(payload.get("job_id", "")).strip()
        if not isinstance(ids, list) or len(ids) < 2 or len(ids) > 4:
            return jsonify({"error": "Select between 2 and 4 candidates to compare."}), 400

        job = STORE.get_job(job_id) if job_id else None
        results = []
        for cid in ids:
            cand = STORE.get_candidate(str(cid))
            if not cand:
                continue
            target_job = job or STORE.get_job(cand["job_id"])
            if target_job:
                analysis = evaluate_candidate_for_job(
                    cand.get("resume_text", ""), target_job, filename=cand.get("filename", "")
                )
            else:
                analysis = {
                    "scores": cand.get("scores", {}),
                    "matched_required": cand.get("matched_required", []),
                    "missing_required": cand.get("missing_required", []),
                    "matched_preferred": cand.get("matched_preferred", []),
                    "missing_preferred": cand.get("missing_preferred", []),
                    "years_experience": cand.get("years_experience", 0),
                    "education_level": cand.get("education_level", "None"),
                    "skills": cand.get("skills", []),
                    "fit_label": cand.get("fit_label", ""),
                    "strengths": cand.get("strengths", []),
                    "gaps": cand.get("gaps", []),
                    "summary": cand.get("summary", ""),
                }
            results.append(
                {
                    "candidate_id": cand["candidate_id"],
                    "name": cand["name"],
                    "email": cand.get("email", ""),
                    "status": cand.get("status", "New"),
                    "location": cand.get("location", ""),
                    "job_title": target_job["title"] if target_job else "Unknown Role",
                    **analysis,
                }
            )

        if len(results) < 2:
            return jsonify({"error": "Could not load at least 2 valid candidates."}), 404

        results.sort(key=lambda r: safe_float((r.get("scores") or {}).get("overall", 0)), reverse=True)
        skill_sets = [set(r.get("skills", [])) for r in results]
        shared_skills = sorted(set.intersection(*skill_sets)) if skill_sets else []
        all_skills = sorted(set.union(*skill_sets)) if skill_sets else []

        top = results[0]
        runner = results[1]
        margin = round(
            safe_float(top["scores"].get("overall", 0)) - safe_float(runner["scores"].get("overall", 0)), 1
        )
        recommendation = (
            f"{top['name']} leads this comparison with {top['scores'].get('overall', 0):.1f}% overall match "
            f"(+{margin} pts ahead of {runner['name']}), matching {len(top.get('matched_required', []))} required skills "
            f"with {top.get('years_experience', 0):g} yrs estimated experience."
        )
        return jsonify(
            {
                "job": job,
                "candidates": results,
                "shared_skills": shared_skills,
                "all_skills": all_skills,
                "recommendation": recommendation,
            }
        )
    except Exception as exc:
        return handle_store_error(exc)


# --- Notifications API ---


@app.route("/api/notifications", methods=["GET"])
def api_notifications():
    try:
        event_type = request.args.get("event_type", "").strip()
        status = request.args.get("status", "").strip()
        items = STORE.list_notifications(limit=250)
        if event_type and event_type != "all":
            items = [n for n in items if n.get("event_type") == event_type]
        if status and status != "all":
            items = [n for n in items if n.get("status") == status]
        return jsonify(
            {
                "count": len(items),
                "notifications": items,
                "mode": RUNTIME_INFO["active_mode"],
                "sns_configured": RUNTIME_INFO["sns_configured"],
                "sns_topic_arn": RUNTIME_INFO["sns_topic_arn"],
            }
        )
    except Exception as exc:
        return handle_store_error(exc)


@app.route("/api/notifications/test", methods=["POST"])
def api_notifications_test():
    try:
        payload = request.get_json(silent=True) or {}
        subject = str(payload.get("subject", "Test Alert from Resume Analyzer")).strip() or "Test Alert"
        message = (
            str(payload.get("message", "")).strip()
            or "This is a verification alert confirming Amazon SNS notification flow (or local simulation in demo mode)."
        )
        recipient = str(payload.get("recipient", "")).strip()
        event = NOTIFIER.publish(
            event_type="test_notification",
            subject=subject,
            message=message,
            recipient=recipient,
        )
        return jsonify({"message": f"Notification {event['status']}.", "notification": event}), 201
    except Exception as exc:
        return handle_store_error(exc)


@app.route("/api/notifications/<event_id>", methods=["DELETE"])
def api_notification_delete(event_id: str):
    try:
        ok = STORE.delete_notification(event_id)
        if not ok:
            return jsonify({"error": "Notification not found."}), 404
        return jsonify({"message": "Notification removed."})
    except Exception as exc:
        return handle_store_error(exc)


# =============================================================================
# Entrypoint
# =============================================================================

if __name__ == "__main__":
    host = os.getenv("FLASK_HOST", "127.0.0.1")
    port = int(os.getenv("FLASK_PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() in {"1", "true", "yes"}
    logger.info("Starting Resume Analyzer in '%s' mode on http://%s:%s", RUNTIME_INFO["active_mode"], host, port)
    app.run(host=host, port=port, debug=debug)
