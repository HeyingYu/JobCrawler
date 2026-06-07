# Daily Job Crawler

Pulls newly-posted software-engineering roles from target companies' **official
public job-board APIs** (Greenhouse, Lever, Ashby), scores each against your
resume signals (distributed systems, cloud infra, SDK/API, RBAC, Azure/Spark,
incident/observability, etc.), flags likely H1B sponsors, and writes the matches
to a dated CSV — de-duplicating so you only ever see *new* postings.

It does **not** scrape LinkedIn, Indeed, or any site whose Terms prohibit it.
Those companies block automated access and have litigated over it; the official
board APIs exist precisely for this use and are the reliable, durable source.

## Files
- `crawler.py` — the crawler. All config (companies, keywords, filters) is at the top.
- `custom_fetchers.py` — fetchers for Amazon, Google, Uber, TikTok, Microsoft, Meta
  (their own career sites). Best-effort; see the caveat below.
- `build_h1b_lookup.py` — one-time-per-quarter prep that turns the DOL LCA Excel
  into `h1b_sponsors.csv` (real certified counts + median wage).
- `send_email.py` — emails the day's matches (HTML summary + CSV attachment) via
  Gmail SMTP. Reads credentials from env vars / GitHub secrets.
- `.github/workflows/daily-crawl.yml` — runs it all automatically every day.
- `requirements.txt` — `requests` (+ `openpyxl` for the H1B prep step).

## Output
`job_matches_YYYY-MM-DD.csv` with columns:
`score, h1b_sponsor, h1b_certified, h1b_median_wage, company, title, location, posted, keyword_hits, url`
Sorted highest-score first. `seen_jobs.json` tracks what you've already been shown.

---

## Option A — Fully automated (GitHub Actions, recommended)
The "set it and forget it" version. Runs in the cloud, no machine needs to be on.

1. Create a new **private** GitHub repo.
2. Add `crawler.py`, `custom_fetchers.py`, `send_email.py`, `requirements.txt`,
   and the `.github/` folder.
3. Push. That's it — Actions runs daily at 8 AM Pacific, emails you the matches,
   and commits a fresh CSV into the repo. Open the Actions tab → "Run workflow"
   to test immediately.

### Email delivery setup (one-time, ~5 min)
Results email to **ydana609@gmail.com**. To enable it, you need a Gmail **app
password** (a 16-char token, NOT your real password) so the workflow can send
mail without exposing your account:

1. Enable 2-Step Verification on the Gmail account you'll send *from*:
   https://myaccount.google.com/security
2. Create an app password: https://myaccount.google.com/apppasswords
   (pick "Mail" / "Other"). Copy the 16-character value.
3. In your GitHub repo → Settings → Secrets and variables → Actions → New
   repository secret, add two secrets:
   - `GMAIL_USER` = the Gmail address you're sending from
   - `GMAIL_APP_PASSWORD` = the 16-char app password (no spaces)

That's it. The workflow reads them at runtime; they're never written to the repo.
You can send from ydana609@gmail.com to itself, or from any Gmail account.

If you'd rather not deal with app passwords, tell me and I'll swap in a
transactional-email service (SendGrid/Resend free tier) instead — same idea, an
API key as a secret.

## Option B — Run locally on a schedule

**Mac / Linux (cron):**
```bash
pip3 install requests
crontab -e
# add this line (runs 8 AM daily, writes CSVs to ~/job_matches):
0 8 * * * JOB_OUTPUT_DIR=$HOME/job_matches /usr/bin/python3 /path/to/crawler.py
```

**Windows (Task Scheduler):**
1. `pip install requests`
2. Task Scheduler → Create Basic Task → Daily → 8:00 AM
3. Action: Start a program → `python` → arguments: `C:\path\to\crawler.py`
4. Set "Start in" to the folder where you want CSVs written.

## Option C — Run it yourself on demand
```bash
python crawler.py
```

---

## Customizing

**Add a company:** find their careers-page board token and add it to the right
list at the top of `crawler.py`. Verify the token resolves:
- Greenhouse: `https://boards-api.greenhouse.io/v1/boards/<token>/jobs`
- Lever: `https://api.lever.co/v0/postings/<token>?mode=json`
- Ashby: `https://api.ashbyhq.com/posting-api/job-board/<token>`

**Tune matching:** edit `KEYWORD_WEIGHTS`, `TITLE_INCLUDE/EXCLUDE`,
`LOCATION_INCLUDE`, and `MIN_SCORE`.

**Widen the freshness window:** bump `DAYS_BACK` (1 = last 24h).

---

## Amazon / Google / Uber / TikTok / Microsoft / Meta

These are now wired in via `custom_fetchers.py`. **Important caveat:** they use
each company's internal, undocumented endpoints — the same ones their own career
pages call. They are not public, supported APIs, so:
- They can change shape or break without notice.
- They may rate-limit or block non-browser clients.
- Each fetcher is isolated: if one breaks, the crawl logs it and keeps going.

The Greenhouse/Lever/Ashby fetchers are your reliable backbone; treat the custom
ones as best-effort bonus coverage. **Meta** is the most fragile — its GraphQL
needs a rotating `doc_id` you'd capture from a browser network tab; it returns
nothing gracefully until you set one. Disable any of these by removing them from
the `CUSTOM` list at the top of `crawler.py`.

Do **not** swap these for LinkedIn/Indeed scraping — that violates their ToS and
they actively block it.

## H1B sponsorship — real DOL counts

The crawler shows real sponsorship data when `h1b_sponsors.csv` is present:
`h1b_sponsor` (Yes/Unknown), `h1b_certified` (count of certified LCAs), and
`h1b_median_wage`. To build/refresh it (once per quarter, ~10 min):

1. Download the latest **LCA Disclosure Data** `.xlsx` from
   https://www.dol.gov/agencies/eta/foreign-labor/performance
   (the OFLC publishes a fresh quarterly file; the most recent covers
   FY2026 through Mar 31, 2026).
2. `pip install openpyxl`
3. `python build_h1b_lookup.py LCA_Disclosure_Data_FY2026_Q2.xlsx`
4. The resulting `h1b_sponsors.csv` is read automatically on the next crawl.

Without that file, the crawler falls back to a curated Yes/Unknown list (no
counts). Only **certified** LCAs are counted as evidence of active sponsorship;
the wage is the median annualized prevailing wage, a rough comp signal.

Note: DOL data is certified-LCA volume, which is a strong but indirect proxy for
sponsorship — a high count means the employer routinely files, not a guarantee
for any specific req. Always confirm sponsorship in the job posting or with the
recruiter.
