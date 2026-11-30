"""Offline tests for the Phase 3 deterministic filters (real Phase 2 edge cases)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from job_tracker.filters.ghost_jobs import (
    SeenLedger,
    clean_salary,
    dedupe_jobs,
    effective_published_at,
    evergreen_match,
    freshness_reason,
    make_fingerprint,
    normalize_title,
)
from job_tracker.filters.language import (
    check_english_friendly,
    find_mandatory_language,
    strip_gender_suffixes,
)
from job_tracker.filters.location import (
    display_location,
    is_placeholder_location,
    normalize_location,
    normalize_workplace_hint,
)
from job_tracker.filters.roles import classify_role
from job_tracker.filters.seniority import classify_seniority
from job_tracker.models import NormalizedJob

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


# --- Location ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected_country", "expected_additional"),
    [
        ("Milan 🇮🇹", "Italy", []),
        ("Lyon 🇫🇷", "France", []),
        ("Berlin Köpenicker Straße 154, 10997 Berlin", "Germany", []),
        ("Jakov-Lind-Straße 2, 1020 Wien", "Austria", []),
        ("Munich, BY, DE", "Germany", []),
        ("Rotterdam, ZH, Netherlands", "Netherlands", []),
        ("Barcelona, CT, Spain", "Spain", []),
        ("Lisbon, PT", "Portugal", []),
        ("Germany; Spain, Barcelona", "Germany", ["Spain"]),
        ("Berlin, Germany; Remote, United States", "Germany", []),
        ("Barcelona | Madrid", "Spain", []),
        ("Paris / London", "France", ["United Kingdom"]),
        ("Anywhere in France, Belgium, Spain", "France", ["Belgium", "Spain"]),
        ("München", "Germany", []),
        ("Köln", "Germany", []),
        ("Zürich", "Switzerland", []),
        ("Wien", "Austria", []),
        ("Warszawa, Masovian Voivodeship, Poland", "Poland", []),
        ("Bruxelles", "Belgium", []),
        ("Milano", "Italy", []),
        ("Kraków", "Poland", []),
        ("Belfast, Northern Ireland", "United Kingdom", []),
        ("London, England", "United Kingdom", []),
        ("Remote - EMEA", "Remote (Europe)", []),
        ("Remote - Europe", "Remote (Europe)", []),
        ("European Union", "Remote (Europe)", []),
        ("EU Remote", "Remote (Europe)", []),
        ("Remote - Global", "Remote (Global)", []),
        ("Remote - Worldwide", "Remote (Global)", []),
        ("Anywhere", "Remote (Global)", []),
        ("Canada, Israel, Poland, Spain, United Kingdom, United States", "Poland",
         ["Spain", "United Kingdom"]),
    ],
)  # fmt: skip
def test_location_resolves_european_countries(
    raw: str, expected_country: str, expected_additional: list[str]
):
    result = normalize_location(raw, hq_country="Germany")
    assert result is not None
    country, additional, _ = result
    assert country == expected_country
    assert additional == expected_additional


@pytest.mark.parametrize(
    "raw",
    [
        "Paris, TX",
        "London, ON",
        "Dublin, OH",
        "Berlin, WI",
        "Athens, GA",
        "Cambridge, MA",
        "Georgia, US",
        "Wilmington, DE",
        "Rhode Island, US",
        "NAMER",
        "APAC",
        "Remote, AMER",
        "Remote (US)",
        "Tirana, Albania",
        "Tirana, Tirana, Albania",
        "Bengaluru, India",
        "New York, New York, United States",
        "Toronto, Ontario, Canada",
        "Turkey Remote",
        "Dubai, United Arab Emirates",
        "Talent Pool",
        "",
    ],
)
def test_location_rejects_non_europe(raw: str):
    assert normalize_location(raw, hq_country="Germany") is None


def test_location_additional_locations_rescue_primary():
    result = normalize_location("New York", ["London", "Toronto"], hq_country="United Kingdom")
    assert result == ("United Kingdom", [], "Unknown")


@pytest.mark.parametrize("raw", ["HQ", "Headquarters", "Headquarter"])
def test_location_hq_falls_back_to_company_hq(raw: str):
    assert normalize_location(raw, hq_country="Netherlands") == ("Netherlands", [], "Unknown")


def test_location_hq_with_non_eu_signal_is_not_rescued():
    assert normalize_location("Framingham, Massachusetts (HQ)", hq_country="Ireland") is None


def test_location_named_hq_city_wins_over_fallback():
    assert normalize_location("Stockholm HQ", hq_country="Germany")[0] == "Sweden"


def test_location_bare_remote_uses_remote_europe_for_european_hq():
    assert normalize_location("Remote", hq_country="Germany") == ("Remote (Europe)", [], "Remote")
    assert normalize_location("Remote", hq_country="Remote (Global)") == (
        "Remote (Global)",
        [],
        "Remote",
    )


def test_location_country_plus_remote_sets_remote_workplace():
    assert normalize_location("Berlin, Germany (Remote)") == ("Germany", [], "Remote")


@pytest.mark.parametrize(
    ("hint", "expected"),
    [
        ("OnSite", "On-site"),
        ("onsite", "On-site"),
        ("On site", "On-site"),
        ("On-site", "On-site"),
        ("hybrid", "Hybrid"),
        ("Hybrid", "Hybrid"),
        ("Remote", "Remote"),
        ("remote", "Remote"),
        ("On site, Remote", "Remote"),
        (None, "Unknown"),
        ("United States", "Unknown"),
    ],
)
def test_workplace_hint_normalization(hint: str | None, expected: str):
    assert normalize_workplace_hint(hint) == expected


def test_workplace_inference_priority():
    # ATS hint wins over location text
    assert normalize_location("London (Remote)", workplace_hint="hybrid")[2] == "Hybrid"
    # location text when no hint
    assert normalize_location("Hybrid Paris")[2] == "Hybrid"
    # title as last resort
    assert normalize_location("Berlin", title="Backend Engineer (Remote)")[2] == "Remote"
    assert normalize_location("Berlin")[2] == "Unknown"


# --- Language ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "title",
    [
        "Senior Backend Engineer (m/w/d)",
        "ML Engineer (f/m/d)",
        "Data Scientist (m/f/d)",
        "Platform Engineer (d/f/m)",
        "Software Engineer (all genders)",
        "Frontend Engineer (w/m/div.)",
        "Working Student / Werkstudent - AI Engineer (m/w/d)",
        "Junior Data Scientist - Commercial Excellence (m/f/d)",
        "Backend Engineer - Early Stage Startup",
        "Senior Engineer (AI/ML)",
        "Product Engineer, Preferential Pricing",
    ],
)
def test_language_accepts_english_titles(title: str):
    assert check_english_friendly(title).ok, title


@pytest.mark.parametrize(
    "title",
    [
        "Werkstudent Softwareentwicklung (m/w/d)",
        "Softwareentwickler Java (m/w/d)",
        "Fachinformatiker für Systemintegration",
        "Développeur Backend H/F",
        "Data Engineer (H/F)",
        "Stage - Data Scientist",
        "Ingénieur DevOps",
        "Alternance - Développeuse Full Stack",
        "Ontwikkelaar Java",
        "Desarrollador Backend",
        "Sviluppatore Frontend",
        "Systemutvecklare Java",
        "Duales Studium Informatik",
        "Account Executive - German speaking",
        "Account Executive DACH (C1+ German) (m/w/x)",
        "Agente de Contact Center en condición de discapacidad",
    ],
)
def test_language_rejects_non_english_titles(title: str):
    verdict = check_english_friendly(title)
    assert not verdict.ok, title
    assert verdict.reason


def test_language_stopword_layer():
    verdict = check_english_friendly("Analista de Sistemas para el Equipo")
    assert not verdict.ok


@pytest.mark.parametrize(
    "description",
    [
        "Requirements: Fluent German (C1) is mandatory for this role.",
        "You speak fluent German and English.",
        "Business fluent German is required.",
        "German language skills (C1) required.",
        "Fluency in French and English is required.",
        "Verhandlungssicheres Deutsch in Wort und Schrift.",
        "Sehr gute Deutschkenntnisse.",
        "Maîtrise du français indispensable.",
        "Requirements: fluent English. Fluent German required. Spanish is a plus.",
    ],
)
def test_language_rejects_mandatory_local_language(description: str):
    verdict = check_english_friendly("Senior Backend Engineer", description)
    assert not verdict.ok
    assert "mandatory local language" in (verdict.reason or "")


@pytest.mark.parametrize(
    "description",
    [
        "German is a plus.",
        "Fluent German is nice to have.",
        "Fluent German is a nice-to-have, not required.",
        "Knowledge of French would be an advantage.",
        "Native German speakers welcome, but English is our working language. German: kein Muss.",
        "German (C1) is preferred but optional.",
        "Fließend Deutsch ist von Vorteil.",
        "We work in English. Our customers are German.",
    ],
)
def test_language_negation_window_keeps_english_friendly_jobs(description: str):
    assert check_english_friendly("Senior Backend Engineer", description).ok, description


def test_language_window_is_limited_to_60_chars():
    filler = "x" * 70
    text = f"Fluent German required {filler} nice to have"
    assert find_mandatory_language(text) == "Fluent German"


def test_language_rejects_description_written_in_german():
    german = (
        "Wir suchen dich für unser Team. Du bist ein Teamplayer und hast Spaß an der Arbeit "
        "mit unseren Kunden. Wir bieten dir eine spannende Aufgabe und die Möglichkeit, mit "
        "uns zu wachsen. Das erwartet dich bei uns: Du arbeitest mit modernen Tools und bist "
        "für die Entwicklung unserer Plattform verantwortlich. Wir freuen uns auf dich und "
        "deine Bewerbung, die du uns mit deinem Lebenslauf schickst. Sie ist uns wichtig."
    )
    verdict = check_english_friendly("Senior Backend Engineer (m/w/d)", german)
    assert not verdict.ok
    assert "not in English" in (verdict.reason or "")


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Senior Backend Engineer (m/w/d)", "Senior Backend Engineer"),
        ("ML Engineer (f/m/div.)", "ML Engineer"),
        ("Software Engineer (all genders)", "Software Engineer"),
        ("Senior Engineer (AI/ML)", "Senior Engineer (AI/ML)"),
        ("Data Engineer (H/F)", "Data Engineer (H/F)"),  # French marker kept for Layer A
    ],
)
def test_strip_gender_suffixes(title: str, expected: str):
    assert strip_gender_suffixes(title) == expected


# --- Roles ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Senior Machine Learning Engineer", "AI / ML"),
        ("Member of Technical Staff - Post Training", "AI / ML"),
        ("Applied Scientist", "AI / ML"),
        ("AI Engineer (Core Harness)", "AI / ML"),
        ("Embedded Software Engineer", "Embedded / Robotics"),
        ("Staff Robot Control Software Engineer (f/m/d)", "Embedded / Robotics"),
        ("Senior Electronics Engineer", "Embedded / Robotics"),
        ("Application Security Engineer", "Security"),
        ("Product Security Engineer", "Security"),
        ("Site Reliability Engineer", "DevOps / Cloud"),
        ("Senior Platform Engineer, Infrastructure Platform", "DevOps / Cloud"),
        ("iOS Engineer", "Mobile"),
        ("Senior Android Engineer", "Mobile"),
        ("Data Engineer", "Data"),
        ("Analytics Engineer", "Data"),
        ("Data Scientist", "Data"),
        ("Power BI Developer", "Data"),
        ("QA Automation Engineer", "QA / Test"),
        ("Software Engineer in Test", "QA / Test"),
        ("Engineering Manager (Subscriptions)", "Engineering Management"),
        ("Head of Engineering", "Engineering Management"),
        ("Chief Technology Officer (CTO)", "Engineering Management"),
        ("Full-Stack Engineer (Backend Leaning)", "Full-Stack"),
        ("Senior Fullstack Engineer (f/m/d)", "Full-Stack"),
        ("Senior Frontend Engineer", "Frontend"),
        ("Staff Design Engineer", "Frontend"),
        ("Backend Engineer (Go)", "Backend"),
        ("Senior Java Engineer", "Backend"),
        ("Software Engineer", "Software Engineering"),
        ("Solutions Architect", "Other Tech"),
        ("Forward Deployed Engineer", "Other Tech"),
        ("Staff Technical Writer", "Other Tech"),
        ("Data Engineer - Finance", "Data"),
        ("Software Engineer, Growth Marketing", "Software Engineering"),
    ],
)
def test_role_categories(title: str, expected: str):
    assert classify_role(title) == expected


@pytest.mark.parametrize(
    "title",
    [
        "Account Manager",
        "Account Executive, AI Sales",
        "Business Development Representative DACH (m/f/d)",
        "Junior Document Manager",
        "Operations Manager Supply Chain",
        "(Junior) Operations Manager Supply Chain (m/w/d)",
        "HR Business Partner",
        "Warehouse Associate",
        "Sales Engineer",
        "Customer Success Manager",
        "Technical Support Engineer",
        "Senior Recruiter, Engineering",
        "Legal Counsel",
        "Senior Accountant",
        "Product Manager - AI Content Creation",
        "Senior Product Designer",
        "Mechanical Design Engineer",
        "Electrical (Lab) Engineer",
        "Propulsion Test Engineer",
        "Mobile Purchaser",
        "Commercial Learning & Development Manager",
        "Reliability Engineer for Heat Pumps development (f/m/div.)",
        "IT SOX Controls Tester - Cloud Assurance",
        "Data Protection and Compliance Consultant",
        "Marketing Manager",
        "Office Manager",
        "Payroll Specialist",
        "Copywriter",
        "Brand Manager",
        "Driver",
        "Retail Store Associate",
    ],
)
def test_role_rejects_non_tech(title: str):
    assert classify_role(title) is None, title


# --- Seniority -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Senior Engineering Manager", "Manager / Director"),
        ("Senior Manager, Data and AI Platform", "Manager / Director"),
        ("Head of Data", "Manager / Director"),
        ("Director of Engineering", "Manager / Director"),
        ("QA Team Lead", "Manager / Director"),
        ("Working Student - Senior AI Team", "Intern / Working Student"),
        ("Werkstudent Data Engineering (m/w/d)", "Intern / Working Student"),
        ("Software Engineering Intern", "Intern / Working Student"),
        ("Master Thesis: Robot Learning", "Intern / Working Student"),
        ("Internal Tools Engineer", "Unspecified"),
        ("Staff Platform Engineer", "Staff / Principal / Lead"),
        ("Senior Staff Software Engineer", "Staff / Principal / Lead"),
        ("Principal Engineer", "Staff / Principal / Lead"),
        ("Lead Data Scientist", "Staff / Principal / Lead"),
        ("Tech Lead, Payments", "Staff / Principal / Lead"),
        ("Founding Engineer", "Staff / Principal / Lead"),
        ("Senior Backend Engineer", "Senior"),
        ("Sr. Backend Engineer", "Senior"),
        ("Backend Engineer III", "Senior"),
        ("Junior Data Analyst", "Junior / New Grad"),
        ("Graduate Software Engineer", "Junior / New Grad"),
        ("Associate Software Engineer", "Junior / New Grad"),
        ("Software Engineer I", "Junior / New Grad"),
        ("Medior Python Developer", "Mid-Level"),
        ("Software Engineer II", "Mid-Level"),
        ("Mid-Level Frontend Engineer", "Mid-Level"),
        ("Software Engineer", "Unspecified"),
    ],
)
def test_seniority_title_cascade(title: str, expected: str):
    assert classify_seniority(title) == expected


@pytest.mark.parametrize(
    ("hint", "expected"),
    [
        ("Entry Level", "Junior / New Grad"),
        ("Internship", "Intern / Working Student"),
        ("Mid-Senior Level", "Senior"),
        ("Director", "Manager / Director"),
        ("Executive", "Manager / Director"),
        ("student", "Intern / Working Student"),
        ("entry-level", "Junior / New Grad"),
        ("experienced", "Unspecified"),
        ("Not Applicable", "Unspecified"),
    ],
)
def test_seniority_hint_fallback(hint: str, expected: str):
    assert classify_seniority("Software Engineer", hint) == expected


def test_seniority_hint_ignored_when_title_is_specific():
    assert classify_seniority("Senior Software Engineer", "Entry Level") == "Senior"
    assert classify_seniority("Software Engineering Intern", "Mid-Senior Level") == (
        "Intern / Working Student"
    )


# --- Ghost jobs: evergreen, fingerprint, ledger, freshness ---------------------------------


@pytest.mark.parametrize(
    "title",
    [
        "Join our Talent Pool",
        "Talent Community - Engineering",
        "General Application",
        "Spontaneous Application",
        "Speculative Application",
        "Initiativbewerbung (m/w/d)",
        "Future Opportunities",
        "Open Application: Global Manufacturing Operations",
        "Don't see your role? Apply here",
        "General Expression of Interest: Operations",
        "Evergreen - Software Engineer",
        "Always hiring: Backend Engineers",
    ],
)
def test_evergreen_rejection(title: str):
    assert evergreen_match(title)


def test_evergreen_does_not_flag_real_roles():
    assert evergreen_match("Senior Backend Engineer") is None
    assert evergreen_match("Data Engineer - Talent Platform") is None


def test_normalize_title_and_fingerprint():
    assert normalize_title("Senior Backend Engineer (m/w/d)") == "senior backend engineer"
    assert normalize_title("  Senior   Backend-Engineer (all genders)! ") == (
        "senior backend engineer"
    )
    assert normalize_title("Account Manager — Milan 🇮🇹") == "account manager milan"
    assert make_fingerprint("acme", "senior backend engineer", "Germany") == (
        "acme::senior backend engineer::Germany"
    )


def test_ledger_repost_with_new_ats_id_keeps_original_first_seen():
    ledger = SeenLedger()
    fp = make_fingerprint("acme", "senior backend engineer", "Germany")
    first = NOW - timedelta(days=30)
    assert ledger.observe("acme:1", fp, first) == first
    # Same job reposted under a new ATS id a month later
    assert ledger.observe("acme:2", fp, NOW) == first
    assert ledger.uids["acme:2"].first_seen_at == NOW
    assert ledger.fingerprints[fp].first_seen_at == first
    assert ledger.fingerprints[fp].last_seen_at == NOW


def test_ledger_last_seen_refresh_is_throttled_for_small_diffs():
    ledger = SeenLedger()
    ledger.observe("acme:1", "fp", NOW)
    ledger.observe("acme:1", "fp", NOW + timedelta(days=3))
    assert ledger.uids["acme:1"].last_seen_at == NOW  # unchanged within 7 days
    ledger.observe("acme:1", "fp", NOW + timedelta(days=7))
    assert ledger.uids["acme:1"].last_seen_at == NOW + timedelta(days=7)


def test_effective_date_catches_bumped_updated_at():
    first_seen = NOW - timedelta(days=20)
    bumped_updated_at = NOW - timedelta(hours=2)  # ATS "updated_at" reset today
    effective = effective_published_at(bumped_updated_at, first_seen)
    assert effective == first_seen
    assert freshness_reason(effective, "updated", NOW) is not None


def test_effective_date_without_ats_date_uses_first_seen():
    assert effective_published_at(None, NOW) == NOW


@pytest.mark.parametrize(
    ("age_days", "precision", "fresh"),
    [
        (13, "published", True),
        (14, "published", True),
        (15, "published", False),
        (6, "updated", True),
        (8, "updated", False),
        (10, "unknown", True),
        (15, "unknown", False),
    ],
)
def test_freshness_thresholds(age_days: int, precision: str, fresh: bool):
    reason = freshness_reason(NOW - timedelta(days=age_days), precision, NOW)  # type: ignore[arg-type]
    assert (reason is None) is fresh


def test_freshness_thresholds_are_configurable():
    old = NOW - timedelta(days=20)
    assert freshness_reason(old, "published", NOW, max_age_days=30) is None
    assert freshness_reason(NOW - timedelta(days=3), "updated", NOW, max_updated_age_days=2)


def test_ledger_prunes_entries_idle_for_60_days():
    ledger = SeenLedger()
    ledger.observe("acme:old", "acme::old::Germany", NOW - timedelta(days=61))
    ledger.observe("acme:recent", "acme::recent::Germany", NOW - timedelta(days=59))
    removed = ledger.prune(NOW)
    assert removed == 2
    assert set(ledger.uids) == {"acme:recent"}
    assert set(ledger.fingerprints) == {"acme::recent::Germany"}


def test_ledger_round_trip(tmp_path):
    ledger = SeenLedger()
    ledger.observe("b:2", "b::x::France", NOW)
    ledger.observe("a:1", "a::y::Germany", NOW - timedelta(days=1))
    data = ledger.to_json()
    assert list(data["uids"]) == ["a:1", "b:2"]  # sorted keys
    assert data["uids"]["a:1"] == {
        "first_seen_at": "2026-11-29T12:00:00Z",
        "last_seen_at": "2026-11-29T12:00:00Z",
    }
    path = tmp_path / "ledger.json"
    import json

    path.write_text(json.dumps(data), encoding="utf-8")
    loaded = SeenLedger.load(path)
    assert loaded.to_json() == data
    assert SeenLedger.load(tmp_path / "missing.json").to_json()["uids"] == {}


# --- Ghost jobs: dedup & salary ------------------------------------------------------------


def make_job(**overrides: Any) -> NormalizedJob:
    data: dict[str, Any] = {
        "uid": "acme:1",
        "company_slug": "acme",
        "company_name": "Acme",
        "title": "Senior Backend Engineer (m/w/d)",
        "role_category": "Backend",
        "seniority": "Senior",
        "country": "Germany",
        "location_raw": "Berlin",
        "workplace_type": "On-site",
        "url": "https://example.com/jobs/1",
        "published_at": NOW - timedelta(days=2),
        "ats_provider": "greenhouse",
    }
    data.update(overrides)
    return NormalizedJob.model_validate(data)


def test_dedupe_merges_multi_city_postings():
    jobs = [
        make_job(uid="acme:1", location_raw="Berlin", published_at=NOW - timedelta(days=3)),
        make_job(
            uid="acme:2",
            title="Senior Backend Engineer (f/m/d)",
            country="Netherlands",
            location_raw="Amsterdam",
            workplace_type="Remote",
            published_at=NOW - timedelta(days=1),
        ),
        make_job(
            uid="acme:3",
            country="Spain",
            additional_countries=["Germany", "Portugal"],
            location_raw="Madrid",
            salary_range="EUR 70,000 - 90,000 per year",
            workplace_type="Hybrid",
        ),
        make_job(uid="acme:4", title="Data Engineer", role_category="Data"),
        make_job(uid="other:1", company_slug="other", company_name="Other"),
    ]
    deduped, merged = dedupe_jobs(jobs)
    assert merged == 2
    assert len(deduped) == 3
    canonical = next(
        j for j in deduped if j.company_slug == "acme" and j.role_category == "Backend"
    )
    assert canonical.uid == "acme:2"  # newest posting is canonical
    assert canonical.country == "Netherlands"
    assert canonical.additional_countries == ["Spain", "Germany", "Portugal"]
    assert canonical.workplace_type == "Remote"
    assert canonical.salary_range == "EUR 70,000 - 90,000 per year"
    assert canonical.location_raw == "Amsterdam; Madrid; Berlin"


def test_dedupe_leaves_unique_jobs_untouched():
    jobs = [make_job(uid="acme:1"), make_job(uid="acme:2", title="Frontend Engineer")]
    deduped, merged = dedupe_jobs(jobs)
    assert merged == 0
    assert deduped == jobs


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("EUR 70,000 - 90,000", "EUR 70,000 - 90,000"),
        ("  €46K – €53K •\n €18K – €27K Equity  ", "€46K – €53K • €18K – €27K Equity"),
        ("", None),
        (None, None),
        ("   \n ", None),
    ],
)
def test_clean_salary(raw: str | None, expected: str | None):
    assert clean_salary(raw) == expected


def test_clean_salary_truncates_verbose_text():
    cleaned = clean_salary("EUR 70,000 " + "with lots of extra benefits " * 10)
    assert cleaned is not None
    assert len(cleaned) <= 120
    assert cleaned.endswith("…")


# --- Phase 4 polishes ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Software Engineer", "Software Engineering"),
        ("Senior Software Engineer", "Software Engineering"),
        ("Staff Software Engineer", "Software Engineering"),
        ("Software Developer", "Software Engineering"),
        ("Product Engineer", "Software Engineering"),
        ("Senior Engineer, Payments", "Software Engineering"),
        ("Graduate Software Engineer, Open Source and Linux", "Software Engineering"),
        # specific signals still win
        ("Senior Software Engineer (Frontend focused)", "Frontend"),
        ("Senior Software Engineer - Observability", "DevOps / Cloud"),
        ("Senior Software Engineer - AI Agent Platform", "AI / ML"),
        ("Senior Product Engineer (Full-Stack)", "Full-Stack"),
        ("Senior Mobile Product Engineer", "Mobile"),
        # Other Tech is kept for genuine non-generalist tech roles
        ("Solutions Engineer", "Other Tech"),
        ("Forward Deployed Engineer", "Other Tech"),
        ("Solutions Architect, Enterprise, UK", "Other Tech"),
        ("Technical Writer", "Other Tech"),
        ("IT Platforms Engineer", "Other Tech"),
        ("Implementation Engineer", "Other Tech"),
    ],
)
def test_software_engineering_category(title: str, expected: str):
    assert classify_role(title) == expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Internship in Development of an AI-Based Competitive Database and Product Matching Tool",
         "AI / ML"),
        ("Working Student in Machine Learning / Software Development / Data Science", "AI / ML"),
        ("Working Student Software Development", "Software Engineering"),
        ("Internship: Data Science for Logistics", "Data"),
        ("Werkstudent Data Analytics & Business Intelligence (w/m/div.)", "Data"),
        ("Thesis: Cybersecurity of Connected Vehicles", "Security"),
        ("Internship Robotics Perception", "Embedded / Robotics"),
    ],
)  # fmt: skip
def test_descriptive_student_titles_are_classified(title: str, expected: str):
    assert classify_role(title) == expected


@pytest.mark.parametrize(
    "title",
    [
        "Project management trainee",
        "Working Student Claims Management",
        "Internship in Industrial Engineering & Logistics",
        "Sales Intern - AI Products",
        "Working Student in Marketing Analytics",
        "HR Admin Internship",
    ],
)
def test_student_topic_fallback_keeps_non_tech_out(title: str):
    assert classify_role(title) is None


@pytest.mark.parametrize(
    "value", ["N/A", "n/a", "LOCATION", "Unknown", "None", "", None, " - ", "12345"]
)
def test_placeholder_locations(value):
    assert is_placeholder_location(value)


@pytest.mark.parametrize(
    ("raw", "additional", "country", "hq", "expected"),
    [
        ("N/A", ["London, UK"], "United Kingdom", None, "London, UK"),
        ("LOCATION", [], "United Kingdom", None, "United Kingdom"),
        ("Unknown", ["Berlin", "Munich"], "Germany", None, "Berlin; Munich"),
        ("San Francisco (United States)", ["Freiburg (Germany)"], "Germany", None,
         "Freiburg (Germany)"),
        ("Milan 🇮🇹", [], "Italy", None, "Milan"),
        ("Remote", [], "Remote (Europe)", "Germany", "Remote"),
        ("Headquarters", [], "Netherlands", "Netherlands", "Netherlands (HQ)"),
        ("Berlin, Germany", ["New York"], "Germany", None, "Berlin, Germany"),
        ("Canada", ["Remote - Spain", "Portugal", "Greece", "Poland"], "Spain", None,
         "Remote - Spain; Portugal; Greece (+1 more)"),
    ],
)  # fmt: skip
def test_display_location_never_shows_placeholders(raw, additional, country, hq, expected):
    assert display_location(raw, additional, country=country, hq_country=hq) == expected
