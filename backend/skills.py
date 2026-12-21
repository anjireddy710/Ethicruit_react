"""Skill extraction for Ethicruit: a skill list with synonyms, plus a RapidFuzz typo fallback.

How a skill is found in a resume or job description:
  1. Exact match (case-insensitive, whole words) of the skill's name or any of its aliases,
     e.g. "K8s", "kubernetes" and "Kubernetes" all count as Kubernetes.
  2. If not found exactly, a close spelling of a long alias (6+ letters) is accepted,
     e.g. "Kubernates" or "Javascrpt". Short words are never fuzzy-matched, so "API" can't
     turn into "AI" and "Jira" can't turn into "Java".

To add a skill, add a line to SKILL_ALIASES: "Canonical Name": ["alias 1", "alias 2"].
Avoid aliases that are everyday English words or single letters
(e.g. "Go", "Swift", "Spring", "Rest", "C", "R" on their own).
"""
import re

from rapidfuzz import fuzz, process

# Canonical name -> extra spellings. The canonical name itself is always matched too.
# The first 23 are the original Ethicruit skills, kept in the same order.
SKILL_ALIASES = {
    # --- original 23 ---
    "Python": ["python3", "py3"],
    "Java": ["core java", "java ee", "j2ee", "jdk"],
    "SQL": ["t-sql", "tsql", "pl/sql", "plsql", "sql queries"],
    "C++": ["cpp", "c plus plus"],
    "Machine Learning": ["ml", "machine-learning", "scikit-learn", "sklearn"],
    "AI": ["artificial intelligence", "genai", "generative ai", "gen ai"],
    "JavaScript": ["js", "javascript es6", "es6", "ecmascript", "java script"],
    "React": ["react.js", "reactjs", "react js"],
    "Angular": ["angularjs", "angular.js", "angular js"],
    "Node.js": ["nodejs", "node js"],
    "HTML": ["html5"],
    "CSS": ["css3", "scss", "sass"],
    "Docker": ["containerization", "docker compose", "docker-compose", "dockerfile"],
    "Kubernetes": ["k8s", "kubectl", "aks", "eks", "gke", "openshift"],
    "AWS": ["amazon web services", "ec2"],
    "Lambda": ["serverless functions"],
    "S3": ["amazon s3"],
    "Azure": ["microsoft azure", "azure devops"],
    "GCP": ["google cloud", "google cloud platform"],
    "Cloud": ["cloud computing"],
    "Agile": ["agile methodology", "agile methodologies"],
    "Scrum": ["scrum master", "sprint planning"],
    "Project Management": ["project manager", "pmp", "prince2"],
    # --- languages ---
    "TypeScript": [],
    "C#": ["c sharp", "csharp"],
    "Golang": ["go lang", "go language"],
    "Rust": ["rustlang"],
    "Kotlin": [],
    "Scala": [],
    "Ruby": ["ruby on rails", "ror"],
    "PHP": ["laravel"],
    "R Programming": ["rstudio", "r language"],
    "Bash": ["shell scripting", "shell script", "unix shell"],
    "PowerShell": [],
    # --- frameworks & libraries ---
    ".NET": ["dotnet", ".net core", "asp.net", "asp.net core"],
    "Spring Boot": ["spring framework", "spring mvc", "springboot"],
    "Django": [],
    "Flask": [],
    "FastAPI": ["fast api"],
    "Express.js": ["expressjs", "express js"],
    "Next.js": ["nextjs", "next js"],
    "Vue.js": ["vue", "vuejs", "vue js"],
    "React Native": [],
    "Flutter": ["dart"],
    "Pandas": [],
    "NumPy": [],
    "TensorFlow": ["keras"],
    "PyTorch": [],
    "Spark": ["apache spark", "pyspark", "spark sql"],
    "Hadoop": ["hdfs", "mapreduce", "hive"],
    "Kafka": ["apache kafka"],
    "Airflow": ["apache airflow"],
    # --- data & AI ---
    "Deep Learning": ["neural networks", "neural network", "cnns", "rnn"],
    "NLP": ["natural language processing"],
    "Computer Vision": ["opencv", "image processing"],
    "LLM": ["llms", "large language models", "large language model", "prompt engineering", "rag", "langchain"],
    "Data Analysis": ["data analytics", "data analyst"],
    "Data Engineering": ["data engineer", "etl", "elt", "data pipelines", "data pipeline"],
    "Statistics": ["statistical analysis", "statistical modeling", "hypothesis testing"],
    "Tableau": [],
    "Power BI": ["powerbi", "power-bi"],
    "Excel": ["ms excel", "microsoft excel", "advanced excel", "vlookup", "pivot tables"],
    "Snowflake": [],
    "Databricks": [],
    # --- databases ---
    "PostgreSQL": ["postgres", "psql", "postgre sql"],
    "MySQL": ["my sql"],
    "Oracle": ["oracle db", "oracle database"],
    "SQL Server": ["ms sql", "mssql", "microsoft sql server"],
    "MongoDB": ["mongo", "mongo db"],
    "Redis": [],
    "NoSQL": ["no sql", "cassandra", "dynamodb", "couchbase"],
    "Elasticsearch": ["elastic search", "elk stack", "opensearch"],
    # --- devops & infrastructure ---
    "DevOps": ["dev ops"],
    "CI/CD": ["ci cd", "cicd", "continuous integration", "continuous delivery", "continuous deployment"],
    "Jenkins": [],
    "GitHub Actions": [],
    "GitLab CI": ["gitlab"],
    "Git": ["github", "bitbucket", "version control"],
    "Terraform": ["infrastructure as code", "iac"],
    "Ansible": [],
    "Linux": ["unix", "ubuntu", "red hat", "rhel", "centos"],
    "Microservices": ["microservice", "micro services", "micro-services"],
    "REST API": ["restful", "rest apis", "restful apis", "web services", "api development"],
    "GraphQL": [],
    "Prometheus": ["grafana"],
    "Networking": ["tcp/ip", "dns", "load balancing", "vpc"],
    "Cybersecurity": ["cyber security", "information security", "infosec", "penetration testing", "siem"],
    "CloudFormation": ["cloud formation"],
    # --- testing ---
    "Selenium": ["selenium webdriver"],
    "Cypress": [],
    "Unit Testing": ["unit tests", "junit", "pytest", "jest", "tdd", "test driven development"],
    "QA Testing": ["quality assurance", "manual testing", "test automation", "automation testing"],
    # --- design & product ---
    "Figma": [],
    "UI/UX": ["ui ux", "ux design", "ui design", "user experience", "user interface design"],
    "Product Management": ["product manager", "product owner", "product roadmap"],
    "Jira": ["confluence"],
    # --- enterprise ---
    "Salesforce": ["sfdc"],
    "SAP": ["sap hana", "s/4hana", "abap"],
    "ServiceNow": ["service now"],
}

SKILLS = list(SKILL_ALIASES)

# Every spelling (lower-case) -> canonical name.
_LOOKUP = {}
for _skill, _aliases in SKILL_ALIASES.items():
    for _spelling in [_skill, *_aliases]:
        _LOOKUP[_spelling.lower()] = _skill

# Whole-word matching, longest spelling first, so "AI" doesn't match inside "maintain",
# and "Java" doesn't match inside "JavaScript".
_SKILL_RE = re.compile(
    r"(?<![\w+#])(" + "|".join(re.escape(s) for s in sorted(_LOOKUP, key=len, reverse=True)) + r")(?![\w+#]|\.\w)",
    re.IGNORECASE,
)

# Fuzzy fallback settings: only long spellings, and only very close matches.
FUZZY_MIN_LENGTH = 6
FUZZY_CUTOFF = 88  # rapidfuzz ratio, 0-100. 88 allows one missing/extra letter, or one wrong letter in 9+ letters.
_FUZZY_TARGETS = {
    n: [s for s in _LOOKUP if len(s) >= FUZZY_MIN_LENGTH and len(s.split()) == n and re.fullmatch(r"[a-z ]+", s)]
    for n in (1, 2)
}
_WORD_RE = re.compile(r"[A-Za-z]+")


def _fuzzy_skills(text):
    """Skills whose long alias is spelled almost exactly like a word (or word pair) in the text."""
    words = [w.lower() for w in _WORD_RE.findall(text)]
    found = set()
    candidates = {1: set(words), 2: {f"{a} {b}" for a, b in zip(words, words[1:])}}
    for n, grams in candidates.items():
        for gram in grams:
            if len(gram) < FUZZY_MIN_LENGTH or gram in _LOOKUP:
                continue  # too short to be safe, or already an exact match
            hit = process.extractOne(gram, _FUZZY_TARGETS[n], scorer=fuzz.ratio, score_cutoff=FUZZY_CUTOFF)
            if hit:
                found.add(_LOOKUP[hit[0]])
    return found


def extract_skills(text, fuzzy=True):
    """Canonical skill names found in the text, in SKILLS order."""
    text = text or ""
    found = {_LOOKUP[m.lower()] for m in _SKILL_RE.findall(text)}
    if fuzzy:
        found |= _fuzzy_skills(text)
    return [s for s in SKILLS if s in found]
