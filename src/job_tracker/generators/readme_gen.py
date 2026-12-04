"""README.md and jobs/*.md generators (Jinja2 templates, strict Markdown table escaping)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from job_tracker.generators.common import (
    AI_DATA_ROLES,
    MAINTAINER_EMAIL,
    STUDENT_LEVELS,
    SiteLinks,
    age_label,
    ats_label,
    flag,
    is_new_24h,
    md_cell,
    md_url,
    parse_ts,
    shields_escape,
    slugify,
    visa_label,
)
from job_tracker.io_utils import write_text

README_TEMPLATE = "README.md.j2"
PAGE_TEMPLATE = "country_jobs.md.j2"
README_LIMIT = 40
DEMO_GIF = Path("docs/assets/demo-preview.gif")
MAX_README_BYTES = 100_000


def make_env(templates_dir: Path) -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(templates_dir), encoding="utf-8"),
        autoescape=False,  # Markdown output; every dynamic cell goes through md_cell
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    env.filters["cell"] = md_cell
    env.filters["url"] = md_url
    env.filters["badge"] = shields_escape
    return env


def job_row(job: Mapping[str, Any], reference: datetime) -> dict[str, str]:
    """Pre-formatted, already-escaped cells for the 6-column job table."""
    # Titles stay exactly as the employer posted them, incl. (m/w/d) suffixes (§ 11 AGG).
    title = job["title"]
    level = "" if job["seniority"] == "Unspecified" else f" · {md_cell(job['seniority'])}"
    employment = {"part_time": "Part-time", "contract": "Contract"}.get(job.get("employment_type"))
    if employment:
        level += f" · {employment}"
    tags = job.get("tech_tags") or []
    if tags:
        level += " · " + ", ".join(f"`{md_cell(t)}`" for t in tags[:3])
    extra = len(job["additional_countries"])
    location = f"{flag(job['country'])} {md_cell(job['country'])}"
    if extra:
        location += f" +{extra}"
    if job["workplace_type"] != "Unknown":
        location += f" · {md_cell(job['workplace_type'])}"
    signals = []
    visa = visa_label(job)
    if visa:
        signals.append({"offered": "🛂 Visa Offered", "likely": "🛂 Visa Likely",
                        "no": "🚫 No Sponsorship"}[visa])  # fmt: skip
    if job.get("salary_range"):
        signals.append(f"💰 {md_cell(job['salary_range'])}")
    signals.append(f"`{ats_label(job['ats_provider'])}`")
    return {
        "company": f"**{md_cell(job['company_name'])}**",
        "role": md_cell(title),
        "track": f"{md_cell(job['role_category'])}{level}",
        "location": location,
        "signals": " · ".join(signals),
        "apply": f"{age_label(job['published_at'], reference)} · [Apply ↗]({md_url(job['url'])})",
    }


@dataclass(frozen=True, slots=True)
class Page:
    slug: str
    title: str
    emoji: str
    description: str
    dashboard_url: str
    jobs: list[Mapping[str, Any]]


def _country_matches(country: str) -> Callable[[Mapping[str, Any]], bool]:
    return lambda j: j["country"] == country or country in j["additional_countries"]


def build_pages(jobs: list[Mapping[str, Any]], links: SiteLinks) -> list[Page]:
    countries = sorted({c for j in jobs for c in [j["country"], *j["additional_countries"]]})
    pages = []
    for country in countries:
        matched = [j for j in jobs if _country_matches(country)(j)]
        pages.append(
            Page(
                slug=slugify(country),
                title=f"{country} Tech & AI Jobs",
                emoji=flag(country),
                description=f"Fresh, English-friendly tech & AI roles in {country}.",
                dashboard_url=links.dashboard(country=country),
                jobs=matched,
            )
        )
    pages.append(
        Page(
            slug="ai-ml",
            title="AI, ML & Data Jobs in Europe",
            emoji="🤖",
            description="Fresh AI / ML and Data roles across Europe.",
            dashboard_url=links.dashboard(role="AI / ML"),
            jobs=[j for j in jobs if j["role_category"] in AI_DATA_ROLES],
        )
    )
    pages.append(
        Page(
            slug="internships",
            title="Internships, Working Student & Junior Tech Jobs in Europe",
            emoji="🎓",
            description="Fresh intern, working-student and junior / new-grad tech roles.",
            dashboard_url=links.dashboard(seniority="Intern / Working Student"),
            jobs=[j for j in jobs if j["seniority"] in STUDENT_LEVELS],
        )
    )
    return [p for p in pages if p.jobs]


def render_page(env: Environment, page: Page, reference: datetime, generated_at: str) -> str:
    return env.get_template(PAGE_TEMPLATE).render(
        page=page,
        rows=[job_row(j, reference) for j in page.jobs],
        generated_at=generated_at,
    )


def render_readme(
    env: Environment,
    jobs_payload: Mapping[str, Any],
    stats: Mapping[str, Any],
    links: SiteLinks,
    *,
    has_demo_gif: bool,
    feeds: list[str] | None = None,
) -> str:
    reference = parse_ts(jobs_payload["generated_at"])
    jobs = jobs_payload["jobs"]
    country_rows = []
    # Every country with a jobs/<country>.md page (primary OR additional country).
    for country in sorted({c for j in jobs for c in [j["country"], *j["additional_countries"]]}):
        matched = [j for j in jobs if _country_matches(country)(j)]
        country_rows.append(
            {
                "flag": flag(country),
                "country": md_cell(country),
                "active": len(matched),
                "new_24h": sum(1 for j in matched if is_new_24h(j["published_at"], reference)),
                "page": f"jobs/{slugify(country)}.md",
                "dashboard": md_url(links.dashboard(country=country)),
            }
        )
    country_rows.sort(key=lambda r: (-r["active"], r["country"]))
    headline = stats["headline"]
    sync_label = reference.strftime("%Y-%m-%d %H:%M UTC")
    return env.get_template(README_TEMPLATE).render(
        links=links,
        headline=headline,
        sync_label=sync_label,
        max_age_days=jobs_payload.get("max_age_days", 14),
        country_rows=country_rows,
        rows=[job_row(j, reference) for j in jobs[:README_LIMIT]],
        total_jobs=len(jobs),
        readme_limit=README_LIMIT,
        has_demo_gif=has_demo_gif,
        shortcuts={
            "ai": md_url(links.dashboard(role="AI / ML")),
            "intern": md_url(links.dashboard(seniority="Intern / Working Student")),
            "visa": md_url(links.dashboard(visa=1)),
            "salary": md_url(links.dashboard(salary=1)),
        },
        ats_count=len(stats["ats_breakdown"]),
        maintainer_email=MAINTAINER_EMAIL,
        feeds=feeds or [],
        boards=jobs_payload.get("companies_synced", headline["active_companies"]),
    )


def write_markdown(
    root: Path,
    templates_dir: Path,
    jobs_payload: Mapping[str, Any],
    stats: Mapping[str, Any],
    links: SiteLinks,
    feeds: list[str] | None = None,
) -> dict[str, Any]:
    """Write README.md and jobs/*.md under ``root``; prune stale pages. Returns a summary."""
    env = make_env(templates_dir)
    reference = parse_ts(jobs_payload["generated_at"])
    readme = render_readme(
        env, jobs_payload, stats, links, has_demo_gif=(root / DEMO_GIF).is_file(), feeds=feeds
    )
    size = len(readme.encode("utf-8"))
    if size > MAX_README_BYTES:
        raise ValueError(f"README.md would be {size} bytes (limit {MAX_README_BYTES})")
    write_text(root / "README.md", readme)

    jobs_dir = root / "jobs"
    jobs_dir.mkdir(parents=True, exist_ok=True)
    pages = build_pages(list(jobs_payload["jobs"]), links)
    written = set()
    for page in pages:
        path = jobs_dir / f"{page.slug}.md"
        write_text(path, render_page(env, page, reference, jobs_payload["generated_at"]))
        written.add(path.name)
    removed = []
    for stale in sorted(jobs_dir.glob("*.md")):
        if stale.name not in written:
            stale.unlink()
            removed.append(stale.name)
    gitkeep = jobs_dir / ".gitkeep"
    if written and gitkeep.exists():
        gitkeep.unlink()
    return {"readme_bytes": size, "pages": sorted(written), "removed": removed}
