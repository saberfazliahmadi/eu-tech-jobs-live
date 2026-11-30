"""Phase 4 output generators: weekly stats, LinkedIn digest, README, jobs/*.md, docs data."""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from job_tracker.generators.common import SiteLinks
from job_tracker.generators.readme_gen import write_markdown
from job_tracker.generators.stats_gen import build_weekly_stats, render_linkedin_digest
from job_tracker.io_utils import read_json, write_json, write_text

WEEKLY_STATS_FILE = "weekly_stats.json"
LINKEDIN_DIGEST_FILE = "linkedin_weekly_digest.md"
DOCS_DATA_FILES = ("jobs.json", WEEKLY_STATS_FILE)


def default_templates_dir() -> Path:
    """``./templates`` when run from the repo, else the repo copy next to ``src/``."""
    local = Path("templates")
    if local.is_dir():
        return local
    return Path(__file__).resolve().parents[3] / "templates"


def generate_all(
    *,
    data_dir: Path,
    root: Path,
    links: SiteLinks,
    templates_dir: Path | None = None,
    hq_countries: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Regenerate every Phase 4 artifact from ``data_dir`` (no network access).

    Reads ``jobs.json`` + ``sync_health.json``; writes ``weekly_stats.json``,
    ``linkedin_weekly_digest.md``, ``README.md``, ``jobs/*.md`` and ``docs/data/*.json``.
    """
    jobs_payload = read_json(data_dir / "jobs.json")
    health_path = data_dir / "sync_health.json"
    health_payload = read_json(health_path) if health_path.exists() else {}

    stats = build_weekly_stats(jobs_payload, health_payload, links, hq_countries=hq_countries)
    write_json(data_dir / WEEKLY_STATS_FILE, stats)
    write_text(data_dir / LINKEDIN_DIGEST_FILE, render_linkedin_digest(stats, links))

    markdown = write_markdown(
        root, templates_dir or default_templates_dir(), jobs_payload, stats, links
    )

    docs_data = root / "docs" / "data"
    docs_data.mkdir(parents=True, exist_ok=True)
    for name in DOCS_DATA_FILES:
        shutil.copyfile(data_dir / name, docs_data / name)
    gitkeep = root / "docs" / ".gitkeep"
    if gitkeep.exists():
        gitkeep.unlink()

    return {"stats": stats, **markdown}


__all__ = ["generate_all", "default_templates_dir", "SiteLinks"]
