# 🚀 Launch Checklist

One-page runbook to take the repository live on GitHub Actions, GitHub Pages and Discussions.

## 1. Connect the remote and regenerate URLs

```bash
git remote add origin https://github.com/saberfazliahmadi/eu-tech-jobs-live.git   # skip if already set
git remote get-url origin

# Rebuild README, jobs/*.md, stats and docs with the real repo / Pages URLs (offline, no fetching)
python -m job_tracker.main --generate-only --no-ledger-write

git add -A
git commit -m "chore: launch configuration"
git push -u origin main
```

URLs resolve in this order: `--repo-url` / `--site-url` flags, then `REPO_URL` / `SITE_BASE_URL` environment variables, then `git remote get-url origin`. For this repo, the Pages URL becomes `https://saberfazliahmadi.github.io/eu-tech-jobs-live/`.

## 2. One-time repository settings (4 clicks)

1. **Pages:** *Settings → Pages → Build and deployment → Source:* **GitHub Actions**.
2. **Discussions:** *Settings → General → Features →* enable **Discussions**. Then in *Discussions → Categories*, create these 6 categories. Pick the emoji with the category's emoji picker, not in the name. Open each category and check its URL ends with the slug shown:

   | Category name (exact) | Format | Expected slug |
   |:--|:--|:--|
   | Rules and Announcements | Announcement | `rules-and-announcements` |
   | Referrals DACH | Open-ended discussion | `referrals-dach` |
   | Referrals Benelux UK IE | Open-ended discussion | `referrals-benelux-uk-ie` |
   | Referrals Rest of Europe Remote | Open-ended discussion | `referrals-rest-of-europe-remote` |
   | Hiring Managers Direct Teams | Open-ended discussion | `hiring-managers-direct-teams` |
   | Feedback | Open-ended discussion | `feedback` |

   The 4 referral slugs must match the files in `.github/DISCUSSION_TEMPLATE/` and the list in `lock-stale-referrals.yml`.
3. **Actions permissions:** *Settings → Actions → General → Workflow permissions:* select **Read and write permissions** and tick **Allow GitHub Actions to create and approve pull requests**. This is needed by `issue-to-pr.yml`.
4. **First run:** *Actions → **Daily Job Sync & Deploy** → Run workflow*. When it finishes, the dashboard is live, and it then runs every day at 06:17 UTC.

Also create two labels (*Issues → Labels*): **`company-request`** (applied automatically by the issue form) and **`create-pr`** (a maintainer adds it to trigger the automatic draft PR).

> Draft PRs opened by the workflow use the built-in `GITHUB_TOKEN`, and GitHub does not start other workflows for those PRs. Before merging, click **Ready for review** and then close and reopen the PR (or push a commit) so **Validate PR** runs its live probe.

## 3. Pinned post for 📢 Rules and Announcements

Copy this into a new discussion in *Rules and Announcements*, then pin it:

```markdown
## 🤝 Welcome to the Referral Hub

This hub connects candidates with **people who can refer them** at European tech & AI companies.

**Rules (Referrer-First, Minimal-Data)**
1. Only employees who can refer, or hiring managers, open threads, in the right category (DACH · Benelux/UK/IE · Rest of Europe & Remote · Hiring Managers).
2. **Never post personal data**: no emails, phone numbers, addresses, CVs or immigration / work-permit details. If you want to connect, use a public profile (e.g. LinkedIn) and continue privately.
3. **Not a recruitment agency:** this is an open-source community forum, not an employment broker. Referrer identities and employment are **not verified** — never pay anyone or send sensitive documents.
4. Threads auto-lock after **14 days**, or when the author comments `[CLOSED]`.
5. No spam, no paid referrals, be kind. Rule-breaking posts are removed.
6. Posted personal data by mistake? Edit or delete it, or email saber.fazliahmadi@studium.uni-hamburg.de — it is removed within **72 hours**.

**Candidates: reply to a thread with exactly 4 lines**
Role: <job title + link from the dashboard>
Fit: <1 line — your most relevant experience>
Location / relocation needed: <city or remote> (optional)
Profile: <optional public link (GitHub/LinkedIn) — or ask the referrer to reach out>

🔎 Find roles first: https://saberfazliahmadi.github.io/eu-tech-jobs-live/
🔒 Privacy & Legal: https://saberfazliahmadi.github.io/eu-tech-jobs-live/privacy.html
```

## 4. Launch-day sanity check

- [ ] The dashboard loads and shows the "Live • Synced …" status.
- [ ] Sharing the dashboard URL on LinkedIn shows the 1200×630 preview card (check with LinkedIn's Post Inspector).
- [ ] The README badges and the country table render on the repository page.
- [ ] A test "Add a company" issue labelled `create-pr` produces a draft PR, or a polite explanation comment.
- [ ] `data/linkedin_weekly_digest.md` is reviewed and posted.
