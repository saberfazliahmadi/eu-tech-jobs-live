import json
from pathlib import Path

import pytest

from job_tracker.registry import (
    RegistryValidationError,
    load_companies,
    load_company_file,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPANIES_DIR = REPO_ROOT / "companies"
ALL_PROVIDERS = {"greenhouse", "lever", "ashby", "smartrecruiters", "personio"}


def write_company(directory: Path, filename: str, **overrides) -> Path:
    slug = overrides.pop("slug", Path(filename).stem)
    data = {
        "slug": slug,
        "name": slug.title(),
        "website": f"https://{slug}.example",
        "ats_provider": "greenhouse",
        "ats_token": slug,
        "hq_country": "Germany",
    }
    data.update(overrides)
    path = directory / filename
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


# --- Real registry -------------------------------------------------------------------------


def test_real_registry_loads_and_covers_all_providers():
    companies = load_companies(COMPANIES_DIR)
    assert 75 <= len(companies) <= 100
    assert {c.ats_provider for c in companies} == ALL_PROVIDERS
    for provider in ALL_PROVIDERS:
        assert sum(c.ats_provider == provider for c in companies) >= 5


def test_real_registry_files_are_canonically_formatted():
    """2-space indent, UTF-8, LF-only, single trailing newline (matches the probe writer)."""
    for path in sorted(COMPANIES_DIR.glob("*.json")):
        raw = path.read_bytes()
        assert b"\r" not in raw, f"{path.name}: CRLF line endings"
        text = raw.decode("utf-8")
        expected = json.dumps(json.loads(text), indent=2, ensure_ascii=False) + "\n"
        assert text == expected, f"{path.name}: not canonically formatted"


def test_real_registry_visa_claims_are_conservative():
    for company in load_companies(COMPANIES_DIR):
        assert company.visa_sponsorship in {"likely", "unknown"}, company.slug
        if company.visa_sponsorship == "likely":
            assert company.visa_notes, f"{company.slug}: 'likely' requires visa_notes"


def test_real_registry_sorted_by_slug():
    slugs = [c.slug for c in load_companies(COMPANIES_DIR)]
    assert slugs == sorted(slugs)


# --- Single file ---------------------------------------------------------------------------


def test_load_company_file_valid(tmp_path):
    path = write_company(tmp_path, "acme.json")
    company = load_company_file(path)
    assert company.slug == "acme"


def test_filename_slug_mismatch(tmp_path):
    path = write_company(tmp_path, "acme.json", slug="acme-ai")
    with pytest.raises(RegistryValidationError, match="does not match slug") as exc_info:
        load_company_file(path)
    assert str(path) in str(exc_info.value)


def test_filename_case_mismatch(tmp_path):
    path = write_company(tmp_path, "Acme.json", slug="acme")
    with pytest.raises(RegistryValidationError, match="does not match slug"):
        load_company_file(path)


def test_invalid_json(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text('{"slug": "broken",', encoding="utf-8")
    with pytest.raises(RegistryValidationError, match="invalid JSON") as exc_info:
        load_company_file(path)
    assert str(path) in str(exc_info.value)


def test_non_object_json(tmp_path):
    path = tmp_path / "list.json"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(RegistryValidationError, match="must be an object"):
        load_company_file(path)


def test_schema_validation_error_includes_path_and_field(tmp_path):
    path = write_company(tmp_path, "acme.json", hq_country="Atlantis")
    with pytest.raises(RegistryValidationError, match="hq_country") as exc_info:
        load_company_file(path)
    assert str(path) in str(exc_info.value)


def test_extra_field_rejected(tmp_path):
    path = write_company(tmp_path, "acme.json", unknown_key=True)
    with pytest.raises(RegistryValidationError, match="schema validation failed"):
        load_company_file(path)


# --- Directory -----------------------------------------------------------------------------


def test_duplicate_ats_target(tmp_path):
    write_company(tmp_path, "alpha.json", ats_token="shared")
    write_company(tmp_path, "beta.json", ats_token="shared")
    with pytest.raises(RegistryValidationError, match="duplicate ATS target"):
        load_companies(tmp_path)


def test_duplicate_ats_target_case_insensitive(tmp_path):
    write_company(tmp_path, "alpha.json", ats_token="SharedBoard")
    write_company(tmp_path, "beta.json", ats_token="sharedboard")
    with pytest.raises(RegistryValidationError, match="duplicate ATS target") as exc_info:
        load_companies(tmp_path)
    assert "alpha.json" in str(exc_info.value)
    assert "beta.json" in str(exc_info.value)


def test_same_token_different_provider_allowed(tmp_path):
    write_company(tmp_path, "alpha.json", ats_token="shared", ats_provider="greenhouse")
    write_company(tmp_path, "beta.json", ats_token="shared", ats_provider="lever")
    assert len(load_companies(tmp_path)) == 2


def test_sorted_by_slug(tmp_path):
    for name in ["zeta", "alpha", "mu", "beta-2", "beta"]:
        write_company(tmp_path, f"{name}.json")
    assert [c.slug for c in load_companies(tmp_path)] == ["alpha", "beta", "beta-2", "mu", "zeta"]


def test_empty_directory_returns_empty_list(tmp_path):
    assert load_companies(tmp_path) == []


def test_non_json_and_subdirectories_ignored(tmp_path):
    write_company(tmp_path, "acme.json")
    (tmp_path / "README.md").write_text("notes", encoding="utf-8")
    (tmp_path / ".gitkeep").write_text("", encoding="utf-8")
    nested = tmp_path / "nested"
    nested.mkdir()
    write_company(nested, "hidden.json")
    assert [c.slug for c in load_companies(tmp_path)] == ["acme"]


def test_missing_directory(tmp_path):
    with pytest.raises(RegistryValidationError, match="does not exist"):
        load_companies(tmp_path / "nope")


def test_invalid_file_in_directory_propagates(tmp_path):
    write_company(tmp_path, "acme.json")
    (tmp_path / "bad.json").write_text("not json", encoding="utf-8")
    with pytest.raises(RegistryValidationError, match="bad.json"):
        load_companies(tmp_path)
