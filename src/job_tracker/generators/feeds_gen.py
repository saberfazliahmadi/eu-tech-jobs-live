"""Static Atom 1.0 feeds under ``docs/feeds/`` — subscribe in any feed reader, no email needed.

Built with ``xml.etree.ElementTree`` (proper escaping) and fully deterministic: the feed
``updated`` time is the sync time from ``jobs.json``, never the wall clock.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from job_tracker.generators.common import (
    AI_DATA_ROLES,
    STUDENT_LEVELS,
    SiteLinks,
    has_visa_signal,
    parse_ts,
    slugify,
    visa_label,
)
from job_tracker.io_utils import write_text

ATOM_NS = "http://www.w3.org/2005/Atom"
MAX_ENTRIES = 50
COUNTRY_FEEDS = ("Germany", "United Kingdom", "France", "Netherlands", "Spain", "Poland")
ET.register_namespace("", ATOM_NS)

Job = Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class FeedSpec:
    slug: str
    title: str
    dashboard_params: dict[str, str]
    predicate: Callable[[Job], bool]


def _is_remote(job: Job) -> bool:
    return job["workplace_type"] == "Remote" or str(job["country"]).startswith("Remote")


def feed_specs(jobs: list[Job]) -> list[FeedSpec]:
    specs = [
        FeedSpec("all", "All fresh EU tech & AI jobs", {}, lambda j: True),
        FeedSpec("ai-ml", "AI, ML & Data jobs", {"role": "AI / ML"},
                 lambda j: j["role_category"] in AI_DATA_ROLES),
        FeedSpec("internships", "Internships, working student & junior jobs",
                 {"seniority": "Intern / Working Student"},
                 lambda j: j["seniority"] in STUDENT_LEVELS),
        FeedSpec("visa", "Visa offered / likely jobs", {"visa": "1"}, has_visa_signal),
        FeedSpec("remote", "Remote jobs", {"remote": "1"}, _is_remote),
    ]  # fmt: skip
    present = {c for j in jobs for c in [j["country"], *j["additional_countries"]]}
    for country in COUNTRY_FEEDS:
        if country in present:
            specs.append(
                FeedSpec(
                    slugify(country),
                    f"Tech & AI jobs in {country}",
                    {"country": country},
                    lambda j, c=country: j["country"] == c or c in j["additional_countries"],
                )
            )
    return specs


def _summary(job: Job) -> str:
    parts = [job["role_category"]]
    if job["seniority"] != "Unspecified":
        parts.append(job["seniority"])
    location = job["country"]
    if job["additional_countries"]:
        location += f" (+{len(job['additional_countries'])})"
    parts.append(location)
    if job["workplace_type"] != "Unknown":
        parts.append(job["workplace_type"])
    if job.get("salary_range"):
        parts.append(f"Salary: {job['salary_range']}")
    visa = visa_label(job)
    if visa:
        parts.append({"offered": "Visa offered (stated in posting)",
                      "likely": "Visa likely (employer-level, unverified)",
                      "no": "No visa sponsorship (stated in posting)"}[visa])  # fmt: skip
    if job.get("tech_tags"):
        parts.append("Stack: " + ", ".join(job["tech_tags"]))
    parts.append(f"Apply directly via {job['ats_provider']}")
    return " · ".join(parts)


def build_feed(spec: FeedSpec, jobs_payload: Mapping[str, Any], links: SiteLinks) -> str:
    jobs = [j for j in jobs_payload["jobs"] if spec.predicate(j)]
    jobs = sorted(jobs, key=lambda j: (-parse_ts(j["published_at"]).timestamp(), j["uid"]))
    jobs = jobs[:MAX_ENTRIES]

    def sub(parent: ET.Element, tag: str, text: str | None = None, **attrs: str) -> ET.Element:
        element = ET.SubElement(parent, f"{{{ATOM_NS}}}{tag}", attrs)
        if text is not None:
            element.text = text
        return element

    feed_url = f"{links.site_url}feeds/{spec.slug}.xml"
    feed = ET.Element(f"{{{ATOM_NS}}}feed")
    sub(feed, "id", feed_url)
    sub(feed, "title", f"EU Tech & AI Jobs — {spec.title}")
    sub(
        feed,
        "subtitle",
        "Fresh, English-friendly tech & AI jobs in Europe, direct from ATS boards.",
    )
    sub(feed, "updated", jobs_payload["generated_at"])
    sub(feed, "link", rel="self", type="application/atom+xml", href=feed_url)
    sub(
        feed,
        "link",
        rel="alternate",
        type="text/html",
        href=links.dashboard(**spec.dashboard_params),
    )
    author = sub(feed, "author")
    sub(author, "name", "EU Tech & AI Jobs — Live")
    sub(author, "uri", links.repo_url)
    sub(feed, "rights", "Job data © the respective employers. Independent project, not affiliated "
                        "with any listed employer or ATS provider.")  # fmt: skip
    for job in jobs:
        entry = sub(feed, "entry")
        sub(entry, "id", job["url"])
        sub(entry, "title", f"{job['title']} — {job['company_name']} ({job['country']})")
        sub(entry, "link", rel="alternate", type="text/html", href=job["url"])
        sub(entry, "published", job["published_at"])
        sub(entry, "updated", job["published_at"])
        sub(entry, "summary", _summary(job), type="text")
        sub(entry, "category", term=job["role_category"])
        for tag in job.get("tech_tags", []):
            sub(entry, "category", term=tag)
    ET.indent(feed, space="  ")
    body = ET.tostring(feed, encoding="unicode")
    return '<?xml version="1.0" encoding="utf-8"?>\n' + body + "\n"


def write_feeds(root: Path, jobs_payload: Mapping[str, Any], links: SiteLinks) -> list[str]:
    """Write docs/feeds/*.xml, prune feeds that no longer exist; return written names."""
    feeds_dir = root / "docs" / "feeds"
    feeds_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for spec in feed_specs(list(jobs_payload["jobs"])):
        name = f"{spec.slug}.xml"
        write_text(feeds_dir / name, build_feed(spec, jobs_payload, links))
        written.append(name)
    for stale in feeds_dir.glob("*.xml"):
        if stale.name not in written:
            stale.unlink()
    return sorted(written)
