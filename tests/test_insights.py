"""Offline tests for the Posting X-Ray engine (salary, visa/relocation, tech tags)."""

from __future__ import annotations

import pytest

from job_tracker.fetchers.base import normalize_employment_type
from job_tracker.filters.insights import (
    CANONICAL_TAGS,
    MAX_TECH_TAGS,
    extract_insights,
    extract_salary,
    extract_tech_tags,
    extract_visa_and_relocation,
    match_tags,
    taxonomy_payload,
)
from job_tracker.generators.common import has_visa_signal, visa_label

# --- Salary ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Salary: €70,000 - €90,000 per year plus bonus", "€70K – €90K / year"),
        ("The range is £105,000 - £135,000.", "£105K – £135K / year"),
        ("£ 107,077 - £128,493 base", "£107.1K – £128.5K / year"),
        ("EUR 70k-90k", "€70K – €90K / year"),
        ("70-90k EUR gross", "€70K – €90K / year"),
        ("€55.000 - €70.000 brutto", "€55K – €70K / year"),
        ("CHF 120,000 – 150,000 p.a.", "CHF 120K – 150K / year"),
        ("SEK 45 000 - 60 000 per month", "SEK 45K – 60K / month"),
        ("NOK 700 000 — 900 000 per year", "NOK 700K – 900K / year"),
        ("DKK 600,000-800,000", "DKK 600K – 800K / year"),
        ("PLN 15,000 - 22,000 / month", "PLN 15K – 22K / month"),
        ("PLN 180,000 to 260,000 annually", "PLN 180K – 260K / year"),
        ("€3,500 - €4,500 monthly", "€3.5K – €4.5K / month"),
        ("€45 - €60 per hour", "€45 – €60 / hour"),
        ("£450 - £600 per day", "£450 – £600 / day"),
    ],
)
def test_salary_extraction(text: str, expected: str):
    assert extract_salary(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "We raised €50M - €80M in funding last year.",
        "€62,000 to €87 more benefits",  # truncated / garbled range
        "5-7 years of experience",
        "Shift allowance 136 - 172 PLN",  # unperioded, outside annual bounds
        "€10k - €20k relocation budget",
        "Equity: €50,000 - €80,000",
        "Sign-on bonus of €10,000 - €15,000",
        "€3,500 - €4,500",  # monthly-looking numbers without an explicit period
        "€80,000 - €400,000",  # max > 3.5 x min
        "Serving 10,000 - 20,000 customers",
        "",
        None,
    ],
)
def test_salary_false_positives_rejected(text):
    assert extract_salary(text) is None


# --- Visa & relocation -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "visa", "relocation"),
    [
        ("Visa sponsorship is available for this role.", "offered", None),
        ("We sponsor work visas and offer a relocation package.", "offered", True),
        ("We support EU Blue Card applications.", "offered", None),
        ("We are unable to offer visa sponsorship for this role.", "not_offered", None),
        ("Unfortunately, we cannot sponsor visas.", "not_offered", None),
        ("We do not provide visa sponsorship.", "not_offered", None),
        ("No visa sponsorship available.", "not_offered", None),
        ("You must already have the right to work in the UK.", "not_offered", None),
        ("A valid EU work permit is required.", "not_offered", None),
        ("Candidates must be legally eligible to work in Germany.", "not_offered", None),
        # negative always wins over positive / relocation wording
        ("We offer relocation support. Unfortunately we are unable to sponsor visas.",
         "not_offered", True),
        ("Unfortunately we cannot help with relocation or visa support.", "not_offered", False),
        ("No relocation support is offered.", "unknown", False),
        ("We help you relocate to Berlin.", "unknown", True),
        ("Pay with Visa and Mastercard in 30 countries.", "unknown", None),
        ("", "unknown", None),
        (None, "unknown", None),
    ],
)  # fmt: skip
def test_visa_and_relocation_evidence(text, visa, relocation):
    assert extract_visa_and_relocation(text) == (visa, relocation)


def test_negation_window_blocks_positive_match():
    text = "Please note that we do not currently provide visa sponsorship for this position."
    assert extract_visa_and_relocation(text)[0] == "not_offered"


def base_job(**overrides):
    job = {"visa_sponsorship": "unknown", "seniority": "Senior", "visa_evidence": "unknown"}
    job.update(overrides)
    return job


@pytest.mark.parametrize(
    ("job", "label"),
    [
        (base_job(visa_sponsorship="likely"), "likely"),
        (base_job(visa_sponsorship="likely", visa_evidence="not_offered"), "no"),
        (base_job(visa_evidence="offered"), "offered"),
        (base_job(visa_sponsorship="likely", seniority="Intern / Working Student"), None),
        (base_job(seniority="Intern / Working Student", visa_evidence="offered"), "offered"),
        (base_job(), None),
    ],
)
def test_visa_precedence_rules(job, label):
    assert visa_label(job) == label
    assert has_visa_signal(job) is (label in {"offered", "likely"})


# --- Tech tags ----------------------------------------------------------------------------------


def test_taxonomy_size_and_uniqueness():
    assert 50 <= len(CANONICAL_TAGS) <= 60
    assert len(set(CANONICAL_TAGS)) == len(CANONICAL_TAGS)
    payload = taxonomy_payload()
    assert [t["tag"] for t in payload["tags"]] == list(CANONICAL_TAGS)
    assert payload["max_tags_per_job"] == MAX_TECH_TAGS == 8


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("We build services in Go, Python and Rust.", ["Python", "Go", "Rust"]),
        ("Backend in Golang with PostgreSQL and Redis", ["Go", "PostgreSQL", "Redis"]),
        ("Our go-to-market team will go fast. Go-to-Market experience.", []),
        ("Strong JavaScript and TypeScript skills", ["TypeScript", "JavaScript"]),
        ("Java 21, Spring Boot, Kotlin", ["Java", "Kotlin", "Spring"]),
        ("Spring 2027 internship", []),
        ("Social security contributions and a security deposit", []),
        ("Application security and penetration testing", ["Security"]),
        ("Swift action required", []),
        ("SWIFT payments messaging", []),
        ("iOS engineer: Swift, SwiftUI", ["Swift", "iOS"]),
        ("Apache Spark and PySpark data pipelines on Databricks", ["Spark", "Databricks"]),
        ("This role will spark joy", []),
        ("React and Next.js frontend; you react quickly", ["React", "Next.js"]),
        ("LLMs, RAG pipelines, LangChain and PyTorch", ["PyTorch", "LLM", "RAG", "LangChain"]),
        ("K8s, Terraform, AWS and GCP", ["Kubernetes", "Terraform", "AWS", "GCP"]),
        ("C++ and C# developers", ["C++", "C#"]),
        ("CI/CD with GitHub Actions on Linux", ["Linux", "CI/CD"]),
        ("ROS2 for our robotics fleet", ["ROS"]),
        ("Embedded C firmware on microcontrollers", ["Embedded"]),
    ],
)
def test_tag_matching(text, expected):
    assert match_tags(text) == expected


def test_tag_ranking_title_first_and_capped():
    description = " ".join(
        ["Python"] * 5 + ["Kubernetes"] * 4 + ["AWS"] * 3
        + ["Docker", "Terraform", "SQL", "Kafka", "Redis", "Spark data", "Airflow", "dbt"]
    )  # fmt: skip
    tags = extract_tech_tags("Senior Go Engineer (Rust)", description)
    assert tags[:2] == ["Go", "Rust"]  # title tags first, in taxonomy order
    assert tags[2:5] == ["Python", "Kubernetes", "AWS"]  # then by mention count
    assert len(tags) == 8


def test_extract_insights_requires_usable_description():
    short = extract_insights("Backend Engineer", "Python job")  # < 80 chars
    assert not short.has_description and short.tech_tags == [] and short.salary_range is None
    title_tags = extract_insights("Senior Python Engineer", None)
    assert title_tags.tech_tags == ["Python"] and title_tags.has_description is False
    full = extract_insights(
        "Backend Engineer",
        "We build APIs in Python and FastAPI on Kubernetes. Salary: €70,000 - €90,000 per year. "
        "Visa sponsorship is available and we offer a relocation package.",
    )
    assert full.has_description
    assert full.salary_range == "€70K – €90K / year"
    assert (full.visa_evidence, full.relocation_support) == ("offered", True)
    assert full.tech_tags == ["Python", "FastAPI", "Kubernetes"]


# --- Employment type ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (("Full-time",), "full_time"),
        (("FullTime",), "full_time"),
        (("permanent",), "full_time"),
        (("full-or-part-time",), "full_time"),
        (("Part-time",), "part_time"),
        (("working_student",), "part_time"),
        (("Contract",), "contract"),
        (("freelance",), "contract"),
        (("Temporary",), "contract"),
        (("Intern",), "internship"),
        (("trainee",), "internship"),
        (("Other",), None),
        ((None, "Full-time"), "full_time"),
        ((), None),
    ],
)
def test_normalize_employment_type(values, expected):
    assert normalize_employment_type(*values) == expected


def test_substring_hints_never_change_results():
    from job_tracker.filters import insights

    corpus = [
        "Python JavaScript TypeScript Go Golang Rust Java Kotlin C++ C# PHP Ruby on Rails "
        "Scala SQL T-SQL PyTorch Keras "
        "TensorFlow LLMs large language models RAG retrieval-augmented NLP natural language "
        "processing computer vision MLOps ML Ops LangChain LangGraph scikit-learn sklearn CUDA "
        "React ReactJS Next.js Vue Nuxt Angular Node.js nodejs FastAPI Django Spring Boot with "
        "Java Laravel GraphQL Postgres Redis Kafka Apache Spark data dbt Airflow Snowflake "
        "Databricks ClickHouse Docker K8s Terraform AWS Amazon Web Services GCP Google Cloud "
        "Azure Linux CI/CD continuous delivery ROS2 robotics embedded systems firmware RTOS "
        "iOS Swift SwiftUI Android AppSec cyber security DevSecOps penetration testing",
        "We use Go, Python. (Go) developer, Go/Rust, Go 1.22 Engineer.",
    ]
    for text in corpus:
        unhinted = {}
        for tag, _hints, patterns, requires in insights._COMPILED:
            hits = sum(len(p.findall(text)) for p in patterns)
            if hits and (not requires or any(r.search(text) for r in requires)):
                unhinted[tag] = hits
        assert dict(insights.tag_counts(text)) == unhinted
    assert set(insights.tag_counts(corpus[0])) == set(CANONICAL_TAGS)


# --- Live-audit regressions (synthetic sentences modelled on real posting patterns) ----------


def test_multiple_distinct_ranges_are_ambiguous():
    text = (
        "Annual gross base salary ranges: Junior / Mid-level: €45,000–€63,000 Senior: "
        "€65,000–€94,000 Staff: Up to €125,000."
    )
    assert extract_salary(text) is None
    repeated = "Senior Engineer £105,000 - £135,000 + bonus. What you get: £105,000 - £135,000."
    assert extract_salary(repeated) == "£105K – £135K / year"


def test_period_stated_before_the_range():
    text = "The gross monthly salary ranges from 7500€ to 11000€, depending on skills."
    assert extract_salary(text) == "€7.5K – €11K / month"


def test_conditional_sponsorship_is_unknown():
    text = (
        "We can sponsor visas to Germany; for any other country, you need to have existing "
        "right to work."
    )
    assert extract_visa_and_relocation(text)[0] == "unknown"


def test_lowercase_rails_is_not_ruby():
    assert match_tags("Robots navigate without rails and guides.") == []
    assert match_tags("Our stack is composed of Rails, TypeScript and Ruby on Rails.") == [
        "TypeScript",
        "Ruby",
    ]


def test_large_amounts_use_thousands_separator():
    assert extract_salary("SEK 922,500 - 1,153,100 per year") == "SEK 922.5K – 1,153.1K / year"


ISOLATED_TERMS = {
    "Keras": "TensorFlow", "sklearn": "Scikit-learn", "LangGraph": "LangChain",
    "Nuxt": "Vue", "k8s": "Kubernetes", "retrieval-augmented": "RAG",
    "large language models": "LLM", "ecmascript": "JavaScript", "csharp": "C#",
    "Ruby on Rails": "Ruby", "Amazon Web Services": "AWS", "Google Cloud": "GCP",
    "continuous delivery": "CI/CD", "firmware": "Embedded", "AppSec": "Security",
    "Golang": "Go", "T-SQL": "SQL", "Postgres": "PostgreSQL", "ML Ops": "MLOps",
}  # fmt: skip


@pytest.mark.parametrize(("term", "tag"), sorted(ISOLATED_TERMS.items()))
def test_alias_terms_match_in_isolation(term, tag):
    # Each alias alone must survive the substring pre-filter (guards the HINTS table).
    assert match_tags(f"We use {term} daily.") == [tag]
