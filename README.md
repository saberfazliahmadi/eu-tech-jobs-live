# eu-tech-jobs-live

Daily auto-updated tracker of fresh, English-speaking Tech & AI jobs in Europe, pulled directly
from official public ATS systems (Greenhouse, Lever, Ashby, SmartRecruiters, Personio).

> Status: Phase 1 — scaffolding, data models, company registry, unit tests.

## Development

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate   |   Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
pytest -v
ruff check .
```
