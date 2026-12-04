"""Shared helpers for the README / Markdown / stats / dashboard generators."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

DEFAULT_REPO_URL = "https://github.com/OWNER/eu-tech-jobs-live"
DEFAULT_SITE_URL = "https://OWNER.github.io/eu-tech-jobs-live/"

COUNTRY_FLAGS: dict[str, str] = {
    "Germany": "🇩🇪", "Netherlands": "🇳🇱", "United Kingdom": "🇬🇧", "Switzerland": "🇨🇭",
    "Austria": "🇦🇹", "France": "🇫🇷", "Ireland": "🇮🇪", "Sweden": "🇸🇪", "Denmark": "🇩🇰",
    "Norway": "🇳🇴", "Finland": "🇫🇮", "Iceland": "🇮🇸", "Spain": "🇪🇸", "Portugal": "🇵🇹",
    "Italy": "🇮🇹", "Belgium": "🇧🇪", "Luxembourg": "🇱🇺", "Poland": "🇵🇱", "Czechia": "🇨🇿",
    "Estonia": "🇪🇪", "Lithuania": "🇱🇹", "Latvia": "🇱🇻", "Hungary": "🇭🇺", "Romania": "🇷🇴",
    "Croatia": "🇭🇷", "Slovakia": "🇸🇰", "Slovenia": "🇸🇮", "Greece": "🇬🇷", "Bulgaria": "🇧🇬",
    "Remote (Europe)": "🇪🇺", "Remote (Global)": "🌍",
}  # fmt: skip

ATS_LABELS: dict[str, str] = {
    "greenhouse": "Greenhouse",
    "lever": "Lever",
    "ashby": "Ashby",
    "smartrecruiters": "SmartRecruiters",
    "personio": "Personio",
}

VISA_POSITIVE = {"likely", "confirmed"}
STUDENT_LEVELS = {"Intern / Working Student", "Junior / New Grad"}
INTERN_LEVEL = "Intern / Working Student"
MAINTAINER_EMAIL = "ahmadi.saber.germany@gmail.com"
VISA_DISCLAIMER = (
    "Employer-level indicator (unverified) — relocation/visa support varies by role; "
    "confirm on the official posting"
)


def visa_label(job: Any) -> str | None:
    """Single visa rule shared by README, stats, feeds (mirrored in docs/app.js).

    * ``"no"``      — the posting itself says there is no sponsorship (always wins),
    * ``"offered"`` — the posting itself offers visa sponsorship,
    * ``"likely"``  — employer-level indicator (unverified), never on intern roles,
    * ``None``      — no signal.
    """
    evidence = job.get("visa_evidence", "unknown")
    if evidence == "not_offered":
        return "no"
    if evidence == "offered":
        return "offered"
    if job["visa_sponsorship"] in VISA_POSITIVE and job["seniority"] != INTERN_LEVEL:
        return "likely"
    return None


def has_visa_signal(job: Any) -> bool:
    return visa_label(job) in {"offered", "likely"}


AI_DATA_ROLES = {"AI / ML", "Data"}


# --- Repo / site URLs ----------------------------------------------------------------------


def _normalize_git_remote(remote: str) -> str | None:
    """``git@github.com:o/r.git`` / ``https://github.com/o/r.git`` -> ``https://github.com/o/r``."""
    remote = remote.strip()
    match = re.match(r"^git@([^:]+):(.+?)(?:\.git)?/?$", remote)
    if match:
        return f"https://{match.group(1)}/{match.group(2)}"
    match = re.match(r"^(?:https?|ssh)://(?:[^@/]+@)?([^/]+)/(.+?)(?:\.git)?/?$", remote)
    if match:
        return f"https://{match.group(1)}/{match.group(2)}"
    return None


def detect_git_remote(cwd: str | None = None) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            timeout=5,
            cwd=cwd,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return _normalize_git_remote(completed.stdout)


def site_url_from_repo(repo_url: str) -> str | None:
    """``https://github.com/owner/repo`` -> ``https://owner.github.io/repo/``."""
    parts = urlsplit(repo_url)
    segments = [s for s in parts.path.split("/") if s]
    if parts.netloc.lower() != "github.com" or len(segments) < 2:
        return None
    owner, repo = segments[0], segments[1]
    if repo.lower() == f"{owner.lower()}.github.io":
        return f"https://{owner.lower()}.github.io/"
    return f"https://{owner.lower()}.github.io/{repo}/"


def resolve_repo_url(cli_value: str | None = None, *, detect: bool = True) -> str:
    value = cli_value or os.environ.get("REPO_URL") or (detect_git_remote() if detect else None)
    return (value or DEFAULT_REPO_URL).rstrip("/")


def resolve_site_url(repo_url: str, cli_value: str | None = None) -> str:
    value = cli_value or os.environ.get("SITE_BASE_URL") or site_url_from_repo(repo_url)
    value = value or DEFAULT_SITE_URL
    return value if value.endswith("/") else value + "/"


@dataclass(frozen=True, slots=True)
class SiteLinks:
    repo_url: str
    site_url: str

    @property
    def add_company_url(self) -> str:
        return f"{self.repo_url}/issues/new?template=add-company.yml"

    @property
    def feedback_url(self) -> str:
        return f"{self.repo_url}/discussions/categories/feedback"

    @property
    def referral_url(self) -> str:
        return f"{self.repo_url}/discussions"

    @property
    def privacy_url(self) -> str:
        return f"{self.site_url}privacy.html"

    @property
    def star_url(self) -> str:
        return f"{self.repo_url}/stargazers"

    def dashboard(self, **params: Any) -> str:
        """Pre-filtered dashboard deep link, e.g. ``?country=Germany&role=AI+%2F+ML``."""
        clean = {k: v for k, v in params.items() if v not in (None, "", False)}
        if not clean:
            return self.site_url
        return f"{self.site_url}?{urlencode({k: str(v) for k, v in clean.items()})}"

    def as_dict(self) -> dict[str, str]:
        return {
            "repo_url": self.repo_url,
            "site_url": self.site_url,
            "add_company_url": self.add_company_url,
            "referral_url": self.referral_url,
            "feedback_url": self.feedback_url,
            "privacy_url": self.privacy_url,
            "star_url": self.star_url,
        }


# --- Formatting ----------------------------------------------------------------------------


def slugify(value: str) -> str:
    """``Remote (Europe)`` -> ``remote-europe``; ``United Kingdom`` -> ``united-kingdom``."""
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def age_label(published_at: str, reference: datetime) -> str:
    """Compact age relative to the sync time: ``🔥 5h`` (<=24h), ``3d``."""
    age = max(reference - parse_ts(published_at), timedelta(0))
    if age <= timedelta(hours=24):
        hours = int(age.total_seconds() // 3600)
        return f"🔥 {max(hours, 1)}h" if hours else "🔥 <1h"
    return f"{age.days}d"


def is_new_24h(published_at: str, reference: datetime) -> bool:
    return reference - parse_ts(published_at) <= timedelta(hours=24)


_MD_SPECIAL = re.compile(r"([\\`*_\[\]<>|~])")


def md_cell(value: Any) -> str:
    """Escape text for a Markdown table cell: no newlines, escaped ``|`` and markup chars."""
    text = " ".join(str(value if value is not None else "").split())
    return _MD_SPECIAL.sub(r"\\\1", text)


def md_url(url: str) -> str:
    """Make a URL safe inside ``[label](url)`` (spaces/parentheses would end the link)."""
    return quote(url, safe=":/?#[]@!$&'*+,;=%~-._")


def shields_escape(text: str) -> str:
    """Escape static shields.io badge text (``-`` -> ``--``, ``_`` -> ``__``)."""
    return quote(str(text).replace("-", "--").replace("_", "__"), safe="")


def ats_label(provider: str) -> str:
    return ATS_LABELS.get(provider, provider)


def flag(country: str) -> str:
    return COUNTRY_FLAGS.get(country, "🏳️")
