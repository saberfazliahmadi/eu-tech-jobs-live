"""Phase 4 output generators: weekly stats, LinkedIn digest, README, jobs/*.md, docs data."""

from __future__ import annotations

import html
import re
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from job_tracker.filters.insights import taxonomy_payload
from job_tracker.generators.common import SiteLinks
from job_tracker.generators.feeds_gen import write_feeds
from job_tracker.generators.readme_gen import write_markdown
from job_tracker.generators.stats_gen import build_weekly_stats, render_linkedin_digest
from job_tracker.io_utils import read_json, write_json, write_text

WEEKLY_STATS_FILE = "weekly_stats.json"
LINKEDIN_DIGEST_FILE = "linkedin_weekly_digest.md"
DOCS_DATA_FILES = ("jobs.json", WEEKLY_STATS_FILE)
TAXONOMY_FILE = "taxonomy.json"


OG_IMAGE_PATH = "assets/og-card.png"
_META_TAG = re.compile(
    r"(<meta\s+(?:property|name)=\"(?P<key>og:url|og:image|twitter:image)\"\s+content=\")"
    r"[^\"]*(\")"
)


def update_social_meta(index_html: Path, site_url: str) -> bool:
    """Rewrite og:url / og:image / twitter:image in docs/index.html to absolute site URLs.

    Social networks (LinkedIn in particular) need absolute, non-SVG image URLs.
    Returns True when the file changed.
    """
    if not index_html.is_file():
        return False
    image = f"{site_url}{OG_IMAGE_PATH}"
    values = {"og:url": site_url, "og:image": image, "twitter:image": image}
    original = index_html.read_text(encoding="utf-8")
    updated = _META_TAG.sub(
        lambda m: f"{m.group(1)}{html.escape(values[m.group('key')], quote=True)}{m.group(3)}",
        original,
    )
    if updated == original:
        return False
    write_text(index_html, updated)
    return True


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

    feeds = write_feeds(root, jobs_payload, links)
    markdown = write_markdown(
        root, templates_dir or default_templates_dir(), jobs_payload, stats, links, feeds
    )

    docs_data = root / "docs" / "data"
    docs_data.mkdir(parents=True, exist_ok=True)
    for name in DOCS_DATA_FILES:
        shutil.copyfile(data_dir / name, docs_data / name)
    # Shared tech-tag taxonomy: the browser matcher (docs/skills.js) uses the same patterns.
    write_json(docs_data / TAXONOMY_FILE, taxonomy_payload())
    gitkeep = root / "docs" / ".gitkeep"
    if gitkeep.exists():
        gitkeep.unlink()
    update_social_meta(root / "docs" / "index.html", links.site_url)

    return {"stats": stats, "feeds": feeds, **markdown}


__all__ = ["generate_all", "default_templates_dir", "update_social_meta", "SiteLinks"]
