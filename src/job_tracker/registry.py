"""Company registry loader: reads and validates `companies/*.json`."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import ValidationError

from job_tracker.models import CompanyConfig


class RegistryValidationError(Exception):
    """Raised when a company registry file or the registry as a whole is invalid."""


def load_company_file(file_path: Path) -> CompanyConfig:
    """Load and validate a single company JSON file.

    Enforces that the filename stem strictly equals the company's ``slug``.
    """
    file_path = Path(file_path)
    try:
        raw_text = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RegistryValidationError(f"{file_path}: cannot read file ({exc})") from exc

    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise RegistryValidationError(
            f"{file_path}: invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc

    if not isinstance(payload, dict):
        raise RegistryValidationError(
            f"{file_path}: top-level JSON value must be an object, got {type(payload).__name__}"
        )

    try:
        company = CompanyConfig.model_validate(payload)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or '<root>'}: {err['msg']}"
            for err in exc.errors()
        )
        raise RegistryValidationError(f"{file_path}: schema validation failed: {details}") from exc

    if file_path.stem != company.slug:
        raise RegistryValidationError(
            f"{file_path}: filename stem '{file_path.stem}' does not match slug "
            f"'{company.slug}'. Rename the file to '{company.slug}.json' or fix the slug."
        )

    return company


def load_companies(companies_dir: Path) -> list[CompanyConfig]:
    """Load every ``*.json`` company file in ``companies_dir`` (non-recursive).

    Returns companies sorted by ``slug``. Raises :class:`RegistryValidationError`
    if any file is invalid or two files point to the same ATS board.
    """
    companies_dir = Path(companies_dir)
    if not companies_dir.is_dir():
        raise RegistryValidationError(f"{companies_dir}: companies directory does not exist")

    files = sorted(p for p in companies_dir.glob("*.json") if p.is_file())

    companies: list[CompanyConfig] = []
    targets: dict[tuple[str, str], Path] = {}
    for file_path in files:
        company = load_company_file(file_path)
        key = (company.ats_provider, company.ats_token.lower())
        if key in targets:
            raise RegistryValidationError(
                f"{file_path}: duplicate ATS target ({company.ats_provider}, "
                f"'{company.ats_token}') already defined in {targets[key]}"
            )
        targets[key] = file_path
        companies.append(company)

    return sorted(companies, key=lambda c: c.slug)
