# Contributing to EU Tech & AI Jobs — Live

Thanks for helping keep this the cleanest list of fresh, English-friendly tech & AI jobs in Europe. There are four ways to contribute.

## 1. Suggest a company (no code needed)

Open an **[Add a company](https://github.com/saberfazliahmadi/eu-tech-jobs-live/issues/new?template=add-company.yml)** issue and paste the company's **public ATS board URL**:

| ATS | Board URL format |
|:--|:--|
| Greenhouse | `https://job-boards.greenhouse.io/<token>` (also `boards.greenhouse.io`, `job-boards.eu.greenhouse.io`) |
| Lever | `https://jobs.lever.co/<token>` · EU instance: `https://jobs.eu.lever.co/<token>` |
| Ashby | `https://jobs.ashbyhq.com/<token>` |
| SmartRecruiters | `https://jobs.smartrecruiters.com/<token>` |
| Personio | `https://<token>.jobs.personio.de` or `.jobs.personio.com` |

A maintainer reviews the request and adds the `create-pr` label. The board is then **live-probed automatically**, and a draft PR opens with an audit summary showing the board's top locations and sample job titles, so namesake companies are easy to spot. Generic `/careers` pages and LinkedIn links can't be tracked.

## 2. Add a company directly via pull request

Create `companies/<slug>.json`. The filename **must equal** the slug (lowercase letters, digits and hyphens):

```json
{
  "slug": "acme-ai",
  "name": "Acme AI",
  "website": "https://acme.example/",
  "ats_provider": "greenhouse",
  "ats_token": "acmeai",
  "ats_region": "us",
  "personio_tld": "de",
  "hq_country": "Germany",
  "visa_sponsorship": "unknown",
  "visa_notes": null,
  "english_friendly": true,
  "tags": ["ai", "saas"]
}
```

- `ats_provider` is one of `greenhouse`, `lever`, `ashby`, `smartrecruiters`, `personio`.
- `ats_region` is only used by Lever (`eu` for `jobs.eu.lever.co`). `personio_tld` is only used by Personio.
- `hq_country` must be one of the supported European countries (see `src/job_tracker/models.py`).
- **`visa_sponsorship` stays `"unknown"`** unless you can link public evidence that the employer sponsors visas. Never `"confirmed"` without a source.
- Format: 2-space indent, UTF-8, LF line endings, trailing newline.

Verify the file locally before opening the PR:

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m job_tracker.probe --verify-files companies/acme-ai.json   # must be OK with >= 1 job
pytest -v
```

CI runs the same checks and live-probes every added or modified company file.

## 3. Code & filter contributions

The pipeline is deterministic and fully unit-tested:

- `src/job_tracker/fetchers/`: one async fetcher per ATS.
- `src/job_tracker/filters/`: location, English gate, role and seniority classification, and the anti-ghost-job ledger.
- `src/job_tracker/generators/` + `templates/`: README, `jobs/*.md`, weekly stats and the LinkedIn digest.
- `docs/`: the zero-dependency dashboard. Never build markup from job data; use `textContent` or DOM APIs only.

Before pushing:

```bash
ruff check . && ruff format --check . && pytest -v -W error
python -m job_tracker.main --generate-only --no-ledger-write --root /tmp/gen-check
```

When you fix a misclassified job, add the real title or location as a regression test in `tests/test_filters.py`. Generated files (`README.md`, `jobs/`, `data/`, `docs/data/`) are rebuilt by the daily workflow, so please don't edit them by hand.

## 4. Referral Hub rules (Discussions)

The Referral Hub is **Referrer-First and Minimal-Data**:

- Only employees who can refer, or hiring managers, open threads, using the category templates.
- Candidates reply with the 4-line template (role, fit, optional location / relocation need, optional public profile link).
- **Never post personal data**: no emails, phone numbers, addresses, CVs or immigration / work-permit details, in threads or replies. If you want to connect, use a public professional profile and continue privately.
- **Not a recruitment agency:** this is an open-source community forum, not an employment broker. Referrer identities and employment are **not verified** by the maintainer — never pay anyone or send sensitive documents.
- Threads auto-lock after 14 days, or when the author comments `[CLOSED]`.
- No spam, no paid referrals, be kind. Posts that break these rules are removed to protect everyone's privacy (GDPR).

## 5. Disclaimer, privacy & removal requests

> **Independent open-source project.** Not affiliated with, endorsed by, or acting for any listed employer, any ATS provider (Greenhouse, Lever, Ashby, SmartRecruiters, Personio) or the European Union. Listings are provided "as is", without warranty of accuracy, availability, visa sponsorship or hiring outcome. This project is **not a recruitment agency or employment broker**.

- **Employers — opt-out / removal:** email [saber.fazliahmadi@studium.uni-hamburg.de](mailto:saber.fazliahmadi@studium.uni-hamburg.de) or open an issue; we delete `companies/<slug>.json` and the listings disappear within **24 hours** (next daily sync).
- **Personal data posted by mistake** (Discussions, Issues, PRs): edit or delete it, or email [saber.fazliahmadi@studium.uni-hamburg.de](mailto:saber.fazliahmadi@studium.uni-hamburg.de) — removed within **72 hours** (GDPR Art. 17).
- **Privacy & Legal notice:** [saberfazliahmadi.github.io/eu-tech-jobs-live/privacy.html](https://saberfazliahmadi.github.io/eu-tech-jobs-live/privacy.html).

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).
