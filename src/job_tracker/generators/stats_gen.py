"""Weekly market statistics (``data/weekly_stats.json``) and LinkedIn post drafts."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from job_tracker.generators.common import (
    AI_DATA_ROLES,
    STUDENT_LEVELS,
    VISA_DISCLAIMER,
    SiteLinks,
    has_visa_signal,
    iso,
    parse_ts,
    visa_label,
)

WINDOW_DAYS = 7
TOP_COMPANIES = 15
HIGHLIGHT_LIMIT = 10


def _share(count: int, total: int) -> float:
    return round(100.0 * count / total, 1) if total else 0.0


def _breakdown(values: list[str], total: int) -> list[dict[str, Any]]:
    counts = Counter(values)
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [{"name": k, "count": v, "share_pct": _share(v, total)} for k, v in ordered]


def _is_remote(job: Mapping[str, Any]) -> bool:
    return job["workplace_type"] == "Remote" or str(job["country"]).startswith("Remote")


def _brief(job: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "uid": job["uid"],
        "title": job["title"],
        "company_name": job["company_name"],
        "country": job["country"],
        "role_category": job["role_category"],
        "seniority": job["seniority"],
        "salary_range": job["salary_range"],
        "url": job["url"],
        "published_at": job["published_at"],
    }


def _freshest(jobs: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return sorted(jobs, key=lambda j: (-parse_ts(j["published_at"]).timestamp(), j["uid"]))


def build_weekly_stats(
    jobs_payload: Mapping[str, Any],
    health_payload: Mapping[str, Any],
    links: SiteLinks,
    *,
    hq_countries: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Aggregate the current job feed into deterministic weekly statistics.

    "New" is measured by each job's effective ``published_at`` (ATS date capped by our own
    first-seen date) relative to the sync time ``jobs_payload["generated_at"]``.
    """
    jobs: list[Mapping[str, Any]] = list(jobs_payload["jobs"])
    end = parse_ts(jobs_payload["generated_at"])
    start_7d = end - timedelta(days=WINDOW_DAYS)
    start_24h = end - timedelta(hours=24)
    total = len(jobs)

    def published(job: Mapping[str, Any]) -> datetime:
        return parse_ts(job["published_at"])

    new_7d = [j for j in jobs if published(j) >= start_7d]
    new_24h = [j for j in jobs if published(j) >= start_24h]
    raw_scanned = int(health_payload.get("summary", {}).get("raw_jobs", total))

    # Countries (primary country only, so shares add up to 100%).
    by_country: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for job in jobs:
        by_country[job["country"]].append(job)
    top_countries = [
        {
            "country": country,
            "active_jobs": len(items),
            "new_last_7d": sum(1 for j in items if published(j) >= start_7d),
            "share_pct": _share(len(items), total),
            "visa_likely_jobs": sum(1 for j in items if has_visa_signal(j)),
            "pay_transparency_pct": _share(
                sum(1 for j in items if j.get("salary_range")), len(items)
            ),
            "dashboard_url": links.dashboard(country=country),
        }
        for country, items in sorted(by_country.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    ]

    by_company: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for job in jobs:
        by_company[job["company_slug"]].append(job)
    ranked = sorted(
        by_company.items(), key=lambda kv: (-len(kv[1]), kv[1][0]["company_name"].casefold())
    )
    top_companies = []
    for slug, items in ranked[:TOP_COMPANIES]:
        roles = Counter(j["role_category"] for j in items)
        top_companies.append(
            {
                "company_slug": slug,
                "company_name": items[0]["company_name"],
                "hq_country": (hq_countries or {}).get(slug),
                "active_fresh_jobs": len(items),
                "new_last_7d": sum(1 for j in items if published(j) >= start_7d),
                "top_roles": [r for r, _ in sorted(roles.items(), key=lambda kv: (-kv[1], kv[0]))][
                    :3
                ],
            }
        )

    salary_jobs = [j for j in jobs if j.get("salary_range")]
    summary = health_payload.get("summary", {})
    tag_counts = Counter(t for j in jobs for t in j.get("tech_tags", []))
    student_jobs = [j for j in jobs if j["seniority"] in STUDENT_LEVELS]

    return {
        "generated_at": iso(end),
        "window": {"start_utc": iso(start_7d), "end_utc": iso(end), "days": WINDOW_DAYS},
        "max_age_days": int(jobs_payload.get("max_age_days", 14)),
        "headline": {
            "active_fresh_jobs": total,
            "new_in_last_7d": len(new_7d),
            "new_in_last_24h": len(new_24h),
            "active_companies": len(by_company),
            "raw_jobs_scanned": raw_scanned,
            "ghost_and_noise_filtered": max(raw_scanned - total, 0),
            "visa_likely_jobs": sum(1 for j in jobs if has_visa_signal(j)),
            "remote_jobs": sum(1 for j in jobs if _is_remote(j)),
            "intern_working_student_jobs": sum(
                1 for j in jobs if j["seniority"] == "Intern / Working Student"
            ),
            "junior_jobs": sum(1 for j in jobs if j["seniority"] == "Junior / New Grad"),
            "salary_disclosed_jobs": len(salary_jobs),
            "ai_ml_jobs": sum(1 for j in jobs if j["role_category"] == "AI / ML"),
            "ai_data_jobs": sum(1 for j in jobs if j["role_category"] in AI_DATA_ROLES),
            # Posting X-Ray (aggregate only — never per-employer rankings)
            "pay_transparency_pct": _share(len(salary_jobs), total),
            "salary_from_ats_jobs": sum(1 for j in jobs if j.get("salary_source") == "ats"),
            "salary_from_posting_jobs": sum(1 for j in jobs if j.get("salary_source") == "posting"),
            "visa_offered_jobs": sum(1 for j in jobs if visa_label(j) == "offered"),
            "visa_not_offered_jobs": sum(1 for j in jobs if visa_label(j) == "no"),
            "relocation_support_jobs": sum(1 for j in jobs if j.get("relocation_support") is True),
            "english_verified_jobs": sum(
                1 for j in jobs if j.get("language_check") == "description_verified"
            ),
            "hidden_local_lang_filtered": int(summary.get("hidden_local_lang_filtered", 0)),
        },
        "top_countries": top_countries,
        "top_hiring_companies": top_companies,
        "role_breakdown": _breakdown([j["role_category"] for j in jobs], total),
        "seniority_breakdown": _breakdown([j["seniority"] for j in jobs], total),
        "workplace_breakdown": _breakdown([j["workplace_type"] for j in jobs], total),
        "ats_breakdown": _breakdown([j["ats_provider"] for j in jobs], total),
        "employment_breakdown": _breakdown(
            [j.get("employment_type") or "unspecified" for j in jobs], total
        ),
        "top_tech_tags": [
            {"name": t, "count": n, "share_pct": _share(n, total)}
            for t, n in sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:20]
        ],
        "salary_highlights": [_brief(j) for j in _freshest(salary_jobs)[:HIGHLIGHT_LIMIT]],
        "student_and_junior_spotlight": [
            _brief(j) for j in _freshest(student_jobs)[:HIGHLIGHT_LIMIT]
        ],
        "links": links.as_dict(),
    }


# --- LinkedIn digest -----------------------------------------------------------------------


def _fmt(n: int) -> str:
    return f"{n:,}"


def _country_list(stats: Mapping[str, Any], limit: int = 3) -> str:
    countries = stats["top_countries"][:limit]
    return ", ".join(f"{c['country']} ({c['active_jobs']})" for c in countries) or "—"


def render_linkedin_digest(stats: Mapping[str, Any], links: SiteLinks) -> str:
    """Three ready-to-publish LinkedIn post drafts populated with live numbers."""
    h = stats["headline"]
    week = parse_ts(stats["window"]["end_utc"]).strftime("%d %b %Y")
    removed_pct = _share(h["ghost_and_noise_filtered"], h["raw_jobs_scanned"])
    top5 = stats["top_hiring_companies"][:5]
    companies_lines = "\n".join(
        f"{i}. {c['company_name']} — {c['active_fresh_jobs']} open roles"
        for i, c in enumerate(top5, start=1)
    )
    ai_roles = next((r["count"] for r in stats["role_breakdown"] if r["name"] == "AI / ML"), 0)
    salary_lines = "\n".join(
        f"• {s['title']} @ {s['company_name']} ({s['country']}): {s['salary_range']}"
        for s in stats["salary_highlights"][:3]
    )
    students = stats["student_and_junior_spotlight"]
    student_lines = "\n".join(
        f"• {s['title']} @ {s['company_name']} ({s['country']})" for s in students[:5]
    )
    student_total = h["intern_working_student_jobs"] + h["junior_jobs"]

    post1 = f"""## Post 1 — Weekly Market Pulse

🇪🇺 EU Tech & AI job market — week of {week}

This week we scanned {_fmt(h["raw_jobs_scanned"])} postings straight from 5 official ATS APIs \
(Greenhouse, Lever, Ashby, SmartRecruiters, Personio).

{_fmt(h["ghost_and_noise_filtered"])} of them ({removed_pct}%) were stale, evergreen \
"talent pool" ads, non-English, outside Europe or non-tech.

What's left: {_fmt(h["active_fresh_jobs"])} fresh, English-friendly tech roles across \
{h["active_companies"]} companies — {_fmt(h["new_in_last_7d"])} of them new in the last 7 days.

Top 5 hiring companies right now:
{companies_lines or "—"}

Posting X-Ray: {h["pay_transparency_pct"]}% of these roles show pay \
({h["salary_from_posting_jobs"]} ranges read straight from the job ad itself), and \
{_fmt(h["hidden_local_lang_filtered"])} English-titled ads were filtered out because the \
description quietly required a local language.

Every role links directly to the employer's own application page, and stale, evergreen or \
reposted listings are filtered out.

👉 Browse and filter: {links.site_url}

#TechJobs #EuropeJobs #SoftwareEngineering #Hiring #JobSearch
"""

    post2 = f"""## Post 2 — AI/ML & Visa Sponsorship Spotlight

🤖 AI/ML hiring in Europe this week: {_fmt(ai_roles)} open AI/ML roles \
({_fmt(h["ai_data_jobs"])} including data roles).

🛂 {_fmt(h["visa_offered_jobs"])} postings explicitly mention visa sponsorship, and \
{_fmt(h["visa_likely_jobs"])} roles in total carry a visa flag (incl. our employer-level \
"Visa Likely" indicator: {VISA_DISCLAIMER}).

Where the jobs are: {_country_list(stats)}.

💰 {_fmt(h["salary_disclosed_jobs"])} postings disclose salary. A few highlights:
{salary_lines or "• No salary ranges disclosed this week."}

👉 AI/ML roles: {links.dashboard(role="AI / ML")}
👉 Visa-likely roles: {links.dashboard(visa=1)}

#AI #MachineLearning #VisaSponsorship #Relocation #TechJobs
"""

    post3 = f"""## Post 3 — Intern / Working Student & Junior Spotlight

🎓 Students and new grads: {_fmt(student_total)} fresh internship, working-student and junior \
tech roles are open in Europe right now \
({h["intern_working_student_jobs"]} intern / working student, {h["junior_jobs"]} junior).

Freshest picks:
{student_lines or "• Nothing new this week — check back soon."}

All roles are English-friendly and posted within the last {stats["max_age_days"]} days.

👉 Filtered list: {links.dashboard(seniority="Intern / Working Student")}
👉 Junior roles: {links.dashboard(seniority="Junior / New Grad")}

#Internship #WorkingStudent #NewGrad #EntryLevel #TechCareers
"""

    header = (
        f"# LinkedIn Weekly Digest — {week}\n\n"
        f"Auto-drafted from `data/weekly_stats.json` (window {stats['window']['start_utc']} → "
        f"{stats['window']['end_utc']}). Review before posting.\n"
    )
    return "\n".join([header, post1, post2, post3])
