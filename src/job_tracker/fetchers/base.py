"""Shared async fetcher base class, HTTP retry helper, and parsing utilities."""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, ClassVar

import httpx
from defusedxml import DefusedXmlException
from defusedxml.ElementTree import ParseError as XMLParseError
from pydantic import ValidationError

from job_tracker.models import ATSProvider, CompanyConfig, CompanySyncHealth, RawATSJob

logger = logging.getLogger(__name__)

USER_AGENT = "eu-tech-jobs-live/0.1 (+https://github.com/saberfazliahmadi/eu-tech-jobs-live)"
DEFAULT_TIMEOUT_SECONDS = 20.0
DEFAULT_MAX_RETRIES = 2
DEFAULT_BACKOFF_BASE_SECONDS = 1.0
MAX_BACKOFF_SECONDS = 10.0
MAX_ERROR_MESSAGE_LENGTH = 300


class FetchError(Exception):
    """An HTTP-level or transport-level failure while fetching an ATS board."""

    def __init__(self, message: str, http_status: int | None = None) -> None:
        super().__init__(message)
        self.http_status = http_status


class PayloadError(Exception):
    """The ATS responded, but the payload could not be parsed or has an unexpected shape."""


@dataclass(slots=True)
class FetchResult:
    """Outcome of fetching one company's ATS board."""

    jobs: list[RawATSJob]
    health: CompanySyncHealth


def _is_retryable_status(status_code: int) -> bool:
    return status_code == 429 or 500 <= status_code <= 599


def _backoff_delay(attempt: int, base: float, response: httpx.Response | None = None) -> float:
    """Exponential backoff (base * 2**attempt), honoring a numeric Retry-After when present."""
    delay = base * (2**attempt)
    if response is not None:
        retry_after = response.headers.get("Retry-After", "")
        if retry_after.strip().isdigit():
            delay = max(delay, float(retry_after))
    return min(delay, MAX_BACKOFF_SECONDS)


async def request_with_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    method: str = "GET",
    params: dict[str, Any] | None = None,
    accept: str = "application/json",
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_retries: int = DEFAULT_MAX_RETRIES,
    backoff_base: float = DEFAULT_BACKOFF_BASE_SECONDS,
) -> httpx.Response:
    """Send an HTTP request, retrying only on timeouts/network errors, HTTP 429 and 5xx.

    Client errors (4xx other than 429) fail immediately. Raises :class:`FetchError`
    once retries are exhausted or a non-retryable error occurs.
    """
    headers = {"User-Agent": USER_AGENT, "Accept": accept}
    attempts = max_retries + 1
    for attempt in range(attempts):
        is_last = attempt == attempts - 1
        try:
            response = await client.request(
                method, url, params=params, headers=headers, timeout=timeout
            )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            if is_last:
                raise FetchError(
                    f"{type(exc).__name__} after {attempts} attempt(s): {exc}"
                ) from exc
            await asyncio.sleep(_backoff_delay(attempt, backoff_base))
            continue
        except httpx.HTTPError as exc:  # protocol errors, too many redirects, invalid URL...
            raise FetchError(f"{type(exc).__name__}: {exc}") from exc

        status = response.status_code
        if _is_retryable_status(status):
            if is_last:
                raise FetchError(f"HTTP {status} after {attempts} attempt(s)", http_status=status)
            await asyncio.sleep(_backoff_delay(attempt, backoff_base, response))
            continue
        if status >= 400:
            raise FetchError(f"HTTP {status}", http_status=status)
        return response

    raise AssertionError("unreachable")  # pragma: no cover


# --- Parsing helpers -----------------------------------------------------------------------


def clean_str(value: Any) -> str | None:
    """Return a stripped non-empty string, or None."""
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    value = " ".join(value.split())
    return value or None


def unique_strings(values: Iterable[Any], *, exclude: Iterable[str | None] = ()) -> list[str]:
    """Clean, drop empties, and deduplicate (case-insensitively) while preserving order."""
    seen = {e.casefold() for e in exclude if e}
    result: list[str] = []
    for raw in values:
        value = clean_str(raw)
        if value is None or value.casefold() in seen:
            continue
        seen.add(value.casefold())
        result.append(value)
    return result


def parse_iso_datetime(value: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp into an aware UTC datetime.

    Naive timestamps are assumed to be UTC. Returns None for empty/unparseable values.
    """
    text = clean_str(value)
    if text is None:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def epoch_ms_to_utc(value: Any) -> datetime | None:
    """Convert epoch milliseconds into an aware UTC datetime (None if invalid)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        return datetime.fromtimestamp(value / 1000, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


_SCRIPT_STYLE = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
_BLOCK_TAGS = re.compile(r"<\s*(br|/p|/div|/li|/h[1-6]|/tr|li)\b[^>]*>", re.IGNORECASE)
_TAGS = re.compile(r"<[^>]+>")


def html_to_text(value: Any) -> str | None:
    """Convert an HTML fragment (possibly entity-escaped) into plain, single-spaced text."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = html.unescape(value)  # Greenhouse double-escapes: "&lt;p&gt;" -> "<p>"
    text = _SCRIPT_STYLE.sub(" ", text)
    text = _BLOCK_TAGS.sub(" \n ", text)
    text = _TAGS.sub(" ", text)
    text = html.unescape(text)
    lines = (" ".join(line.split()) for line in text.splitlines())
    joined = "\n".join(line for line in lines if line)
    return joined or None


def join_text(*parts: str | None) -> str | None:
    """Join non-empty text parts with newlines (None if all empty)."""
    kept = [p.strip() for p in parts if p and p.strip()]
    return "\n".join(kept) or None


def normalize_employment_type(*values: Any) -> str | None:
    """Map raw ATS employment / schedule values onto the EmploymentType literal.

    Working-student contracts are part-time employment; fixed-term "temporary" roles and
    freelance work map to ``contract``. Unknown values return None.
    """
    for value in values:
        text = clean_str(value)
        if not text:
            continue
        key = re.sub(r"[^a-z]", "", text.casefold())
        if any(t in key for t in ("intern", "praktik", "trainee", "apprentice")):
            return "internship"
        if "workingstudent" in key or "werkstudent" in key:
            return "part_time"
        if "fulltime" in key or "fullorpart" in key:  # Personio "full-or-part-time"
            return "full_time"
        if "parttime" in key:
            return "part_time"
        if any(t in key for t in ("contract", "freelance", "temporary", "temp", "fixedterm")):
            return "contract"
        if any(t in key for t in ("fulltime", "permanent", "regular")):
            return "full_time"
    return None


def decode_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise PayloadError(f"invalid JSON payload: {exc}") from exc


def _truncate(message: str) -> str:
    message = " ".join(message.split())
    if len(message) > MAX_ERROR_MESSAGE_LENGTH:
        return message[: MAX_ERROR_MESSAGE_LENGTH - 3] + "..."
    return message


# --- Base fetcher --------------------------------------------------------------------------


@dataclass(slots=True)
class ParsedBoard:
    """Intermediate result returned by provider-specific fetch logic."""

    jobs: list[RawATSJob]
    raw_count: int
    http_status: int
    skipped: int = 0
    note: str | None = None


class BaseATSFetcher(ABC):
    """Base class for provider fetchers.

    Subclasses implement :meth:`_fetch_board`; :meth:`fetch` wraps it so that any
    HTTP or payload failure becomes an ``status="error"`` health record instead of
    an exception.
    """

    provider: ClassVar[ATSProvider]

    def __init__(
        self,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        backoff_base: float = DEFAULT_BACKOFF_BASE_SECONDS,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_base = backoff_base

    async def fetch(self, client: httpx.AsyncClient, company: CompanyConfig) -> FetchResult:
        try:
            board = await self._fetch_board(client, company)
        except FetchError as exc:
            return self.error_result(company, str(exc), exc.http_status)
        except (PayloadError, DefusedXmlException, XMLParseError) as exc:
            return self.error_result(company, f"payload error: {exc}", 200)
        except Exception as exc:  # defensive: one broken board must never crash the run
            logger.exception("unexpected error fetching %s", company.slug)
            return self.error_result(company, f"unexpected {type(exc).__name__}: {exc}", None)

        notes = [board.note] if board.note else []
        if board.skipped:
            notes.append(f"skipped {board.skipped} malformed posting(s)")
        message = "; ".join(notes) or None
        health = CompanySyncHealth(
            company_slug=company.slug,
            ats_provider=self.provider,
            status="ok",
            http_status=board.http_status,
            raw_jobs_count=board.raw_count,
            kept_jobs_count=len(board.jobs),
            error_message=message,
            checked_at=datetime.now(UTC),
        )
        return FetchResult(jobs=board.jobs, health=health)

    @abstractmethod
    async def _fetch_board(self, client: httpx.AsyncClient, company: CompanyConfig) -> ParsedBoard:
        """Fetch and parse all postings for ``company``."""

    @abstractmethod
    def board_url(self, company: CompanyConfig) -> str:
        """Public API URL used for this company's board."""

    async def _get(
        self,
        client: httpx.AsyncClient,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        accept: str = "application/json",
    ) -> httpx.Response:
        return await request_with_retry(
            client,
            url,
            params=params,
            accept=accept,
            timeout=self.timeout,
            max_retries=self.max_retries,
            backoff_base=self.backoff_base,
        )

    def error_result(
        self, company: CompanyConfig, message: str, http_status: int | None
    ) -> FetchResult:
        health = CompanySyncHealth(
            company_slug=company.slug,
            ats_provider=self.provider,
            status="error",
            http_status=http_status,
            error_message=_truncate(message),
            checked_at=datetime.now(UTC),
        )
        return FetchResult(jobs=[], health=health)

    @staticmethod
    def _parse_items(
        items: Iterable[Any], build: Callable[[dict[str, Any]], RawATSJob | None]
    ) -> tuple[list[RawATSJob], int]:
        """Build jobs from raw items, skipping (and counting) individually malformed ones."""
        jobs: list[RawATSJob] = []
        skipped = 0
        for item in items:
            if not isinstance(item, dict):
                skipped += 1
                continue
            try:
                job = build(item)
            except (ValidationError, ValueError, TypeError, KeyError, AttributeError):
                skipped += 1
                continue
            if job is None:
                continue
            jobs.append(job)
        return jobs, skipped
