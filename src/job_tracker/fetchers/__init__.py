"""Async ATS fetchers and the concurrent multi-company fetch helper."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping

import httpx

from job_tracker.fetchers.ashby import AshbyFetcher
from job_tracker.fetchers.base import USER_AGENT, BaseATSFetcher, FetchResult
from job_tracker.fetchers.greenhouse import GreenhouseFetcher
from job_tracker.fetchers.lever import LeverFetcher
from job_tracker.fetchers.personio import PersonioFetcher
from job_tracker.fetchers.smartrecruiters import SmartRecruitersFetcher
from job_tracker.models import ATSProvider, CompanyConfig

logger = logging.getLogger(__name__)

FETCHER_REGISTRY: dict[ATSProvider, BaseATSFetcher] = {
    "greenhouse": GreenhouseFetcher(),
    "lever": LeverFetcher(),
    "ashby": AshbyFetcher(),
    "smartrecruiters": SmartRecruitersFetcher(),
    "personio": PersonioFetcher(),
}


async def fetch_all_companies(
    companies: list[CompanyConfig],
    concurrency: int = 10,
    *,
    client: httpx.AsyncClient | None = None,
    registry: Mapping[ATSProvider, BaseATSFetcher] | None = None,
) -> list[FetchResult]:
    """Fetch every company's board concurrently. Results keep the input order.

    A single shared ``httpx.AsyncClient`` is used (created here unless one is passed in).
    Failures are reported per company via ``FetchResult.health`` and never raised.
    """
    if concurrency < 1:
        raise ValueError("concurrency must be >= 1")
    fetchers = registry if registry is not None else FETCHER_REGISTRY
    semaphore = asyncio.Semaphore(concurrency)

    async def run_one(http: httpx.AsyncClient, company: CompanyConfig) -> FetchResult:
        fetcher = fetchers[company.ats_provider]
        async with semaphore:
            try:
                return await fetcher.fetch(http, company)
            except Exception as exc:  # fetch() already guards; this is a last resort
                logger.exception("fetcher crashed for %s", company.slug)
                return fetcher.error_result(
                    company, f"unexpected {type(exc).__name__}: {exc}", None
                )

    if client is not None:
        return list(await asyncio.gather(*(run_one(client, c) for c in companies)))

    limits = httpx.Limits(max_connections=max(concurrency * 2, 10))
    async with httpx.AsyncClient(
        follow_redirects=True, headers={"User-Agent": USER_AGENT}, limits=limits
    ) as http:
        return list(await asyncio.gather(*(run_one(http, c) for c in companies)))


__all__ = [
    "FETCHER_REGISTRY",
    "AshbyFetcher",
    "BaseATSFetcher",
    "FetchResult",
    "GreenhouseFetcher",
    "LeverFetcher",
    "PersonioFetcher",
    "SmartRecruitersFetcher",
    "fetch_all_companies",
]
