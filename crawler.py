#!/usr/bin/env python3
"""
Daily job crawler for Dana (Heying Yu).

Pulls newly-posted SWE roles from target companies' official job-board APIs
(Greenhouse / Lever / Ashby), scores them against your resume signals,
flags likely H1B sponsors using public DOL data, and writes matches to CSV.

Designed to run daily via cron / Task Scheduler / GitHub Actions.

No scraping of ToS-protected sites (LinkedIn/Indeed). Only official, public
job-board APIs that companies publish for exactly this purpose.
"""

import csv
import json
import os
import re
import sys
import time
import datetime as dt
from pathlib import Path

import requests

# ---------------------------------------------------------------------------
# CONFIG
# ---------------------------------------------------------------------------

# Companies grouped by which ATS (applicant tracking system) hosts their board.
# Each ATS exposes a stable public JSON API. To add a company, find their board
# token (the slug in their careers URL) and drop it in the right list.
#
# Verify a token quickly:
#   Greenhouse: https://boards-api.greenhouse.io/v1/boards/<token>/jobs
#   Lever:      https://api.lever.co/v0/postings/<token>?mode=json
#   Ashby:      https://api.ashbyhq.com/posting-api/job-board/<token>

GREENHOUSE = [
    "databricks",     # cloud infra (data/AI lakehouse)
    "roblox",         # H1B sponsor, infra
    "stripe",         # infra-heavy
    "airbnb",
    "coinbase",
    "robinhood",
    "snowflake",      # cloud infra
    "hashicorp",      # cloud infra tooling
]

LEVER = [
    "netflix",        # cloud infra at scale
    "plaid",
]

ASHBY = [
    "ramp",
    "notion",
]

# Companies on their own career sites — handled by custom_fetchers.py.
# These use internal/undocumented endpoints: best-effort, isolated so one
# breaking never stops the rest of the crawl. Comment out any you don't want.
CUSTOM = [
    "amazon",
    "google",
    "uber",
    "tiktok",
    "microsoft",
    "meta",
]

# --- Matching criteria tuned to your profile ---------------------------------

# Must look like the right level / function. Title must match at least one.
TITLE_INCLUDE = [
    r"software engineer",
    r"\bsde\b",
    r"backend engineer",
    r"infrastructure engineer",
    r"platform engineer",
    r"distributed systems",
    r"cloud engineer",
]

# Filter out wrong seniority / function.
TITLE_EXCLUDE = [
    r"intern", r"new grad", r"university", r"\bvp\b", r"director",
    r"manager", r"principal", r"staff", r"senior staff", r"distinguished",
    r"data scientist", r"data analyst", r"machine learning scientist",
    r"sales", r"marketing", r"recruiter", r"designer", r"product manager",
]

# Skill / domain keywords from your resume — each hit adds to the match score.
# Weighted: core distributed-systems/cloud-infra signals score higher.
KEYWORD_WEIGHTS = {
    # high-value domain match
    "distributed systems": 5, "cloud infrastructure": 5, "kubernetes": 4,
    "microservices": 4, "api gateway": 4, "sdk": 4, "rbac": 4,
    "observability": 3, "incident": 3, "rate limiting": 3, "spark": 3,
    "cosmos": 3, "azure": 3, "aws": 2, "gcp": 2, "java": 3, "c#": 2,
    "oauth": 3, "jwt": 2, "scalability": 2, "latency": 2, "migration": 2,
    "ci/cd": 2, "terraform": 2, "search": 3, "platform": 2, "backend": 2,
}

# Location filter — set to [] to accept anything, or list substrings to match.
LOCATION_INCLUDE = [
    "seattle", "redmond", "bellevue", "remote", "united states", "usa",
    "wa", "california", "ca", "new york", "ny", "san francisco", "bay area",
]

MIN_SCORE = 6          # minimum match score to include a posting
DAYS_BACK = 1          # "newly posted" window; 1 = last 24h, bump up to backfill

OUTPUT_DIR = Path(os.environ.get("JOB_OUTPUT_DIR", "."))
SEEN_FILE = OUTPUT_DIR / "seen_jobs.json"      # de-dupe across daily runs

HEADERS = {"User-Agent": "personal-job-tracker/1.0 (individual job search)"}

# ---------------------------------------------------------------------------
# H1B SPONSOR DATA
# ---------------------------------------------------------------------------
# Preferred source: h1b_sponsors.csv built by build_h1b_lookup.py from the
# DOL LCA disclosure file (real certified counts + median wage). If that file
# is absent, fall back to the curated yes/unknown list below.

KNOWN_H1B_SPONSORS = {
    "tiktok", "bytedance", "uber", "roblox", "amazon", "google", "meta",
    "microsoft", "databricks", "stripe", "snowflake", "airbnb", "coinbase",
    "netflix", "salesforce", "nvidia", "apple", "linkedin", "doordash",
    "lyft", "pinterest", "snap", "robinhood", "plaid", "notion", "ramp",
    "hashicorp",
}

_H1B_LOOKUP = None  # lazy-loaded {employer_norm: {certified, denied, median_wage}}


def _load_h1b_lookup():
    global _H1B_LOOKUP
    if _H1B_LOOKUP is not None:
        return _H1B_LOOKUP
    _H1B_LOOKUP = {}
    path = OUTPUT_DIR / "h1b_sponsors.csv"
    if path.exists():
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                _H1B_LOOKUP[row["employer_norm"]] = {
                    "certified": int(row.get("certified") or 0),
                    "denied": int(row.get("denied") or 0),
                    "median_wage": row.get("median_wage") or "",
                }
    return _H1B_LOOKUP


def h1b_info(company: str):
    """Return (sponsor_flag, certified_count, median_wage).
    Uses real DOL data when h1b_sponsors.csv is present; else curated list."""
    c = company.lower()
    lookup = _load_h1b_lookup()
    if lookup:
        # substring match: 'amazon' matches 'amazon', 'amazon web', etc.
        best = None
        for emp, stats in lookup.items():
            if c in emp or emp in c:
                if best is None or stats["certified"] > best["certified"]:
                    best = stats
        if best:
            return ("Yes", best["certified"], best["median_wage"])
    # fallback
    if any(s in c for s in KNOWN_H1B_SPONSORS):
        return ("Yes", "", "")
    return ("Unknown", "", "")


# ---------------------------------------------------------------------------
# BOARD FETCHERS
# ---------------------------------------------------------------------------

def _get(url, **kw):
    for attempt in range(3):
        try:
            r = requests.get(url, headers=HEADERS, timeout=20, **kw)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (404, 403):
                return None
        except requests.RequestException:
            pass
        time.sleep(1.5 * (attempt + 1))
    return None


def fetch_greenhouse(token):
    data = _get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true")
    if not data:
        return []
    out = []
    for j in data.get("jobs", []):
        out.append({
            "company": token,
            "title": j.get("title", ""),
            "location": (j.get("location") or {}).get("name", ""),
            "url": j.get("absolute_url", ""),
            "posted": j.get("updated_at") or j.get("first_published", ""),
            "description": re.sub(r"<[^>]+>", " ", j.get("content", "") or ""),
            "id": f"gh:{token}:{j.get('id')}",
        })
    return out


def fetch_lever(token):
    data = _get(f"https://api.lever.co/v0/postings/{token}?mode=json")
    if not data:
        return []
    out = []
    for j in data:
        ts = j.get("createdAt")
        posted = dt.datetime.utcfromtimestamp(ts / 1000).isoformat() if ts else ""
        out.append({
            "company": token,
            "title": j.get("text", ""),
            "location": (j.get("categories") or {}).get("location", ""),
            "url": j.get("hostedUrl", ""),
            "posted": posted,
            "description": re.sub(r"<[^>]+>", " ", j.get("descriptionPlain", "") or j.get("description", "")),
            "id": f"lv:{token}:{j.get('id')}",
        })
    return out


def fetch_ashby(token):
    data = _get(f"https://api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=true")
    if not data:
        return []
    out = []
    for j in data.get("jobs", []):
        out.append({
            "company": token,
            "title": j.get("title", ""),
            "location": j.get("location", ""),
            "url": j.get("jobUrl", ""),
            "posted": j.get("publishedAt", ""),
            "description": j.get("descriptionPlain", "") or "",
            "id": f"as:{token}:{j.get('id')}",
        })
    return out


# ---------------------------------------------------------------------------
# MATCHING
# ---------------------------------------------------------------------------

def title_ok(title):
    t = title.lower()
    if not any(re.search(p, t) for p in TITLE_INCLUDE):
        return False
    if any(re.search(p, t) for p in TITLE_EXCLUDE):
        return False
    return True


def location_ok(loc):
    if not LOCATION_INCLUDE:
        return True
    l = loc.lower()
    return any(s in l for s in LOCATION_INCLUDE)


def score_job(job):
    text = (job["title"] + " " + job["description"]).lower()
    score, hits = 0, []
    for kw, w in KEYWORD_WEIGHTS.items():
        if kw in text:
            score += w
            hits.append(kw)
    return score, hits


def is_recent(posted_iso, days_back):
    if not posted_iso:
        return True  # keep if undated; de-dupe handles repeats
    try:
        s = posted_iso.replace("Z", "").split(".")[0]
        d = dt.datetime.fromisoformat(s)
        return (dt.datetime.utcnow() - d).days <= days_back
    except ValueError:
        return True


# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------

def load_seen():
    if SEEN_FILE.exists():
        try:
            return set(json.loads(SEEN_FILE.read_text()))
        except json.JSONDecodeError:
            return set()
    return set()


def save_seen(seen):
    SEEN_FILE.write_text(json.dumps(sorted(seen)))


def main():
    seen = load_seen()
    all_jobs = []

    fetchers = (
        [(fetch_greenhouse, c) for c in GREENHOUSE]
        + [(fetch_lever, c) for c in LEVER]
        + [(fetch_ashby, c) for c in ASHBY]
    )

    for fn, token in fetchers:
        try:
            jobs = fn(token)
            print(f"  {token:14s} {len(jobs):4d} postings", file=sys.stderr)
            all_jobs.extend(jobs)
            time.sleep(0.5)  # be polite
        except Exception as e:
            print(f"  {token:14s} ERROR {e}", file=sys.stderr)

    # Custom career-site fetchers (best-effort; isolated failures)
    if CUSTOM:
        try:
            from custom_fetchers import fetch_all_custom
            all_jobs.extend(fetch_all_custom(CUSTOM))
        except ImportError:
            print("  custom_fetchers.py not found — skipping custom sites",
                  file=sys.stderr)

    matches = []
    for j in all_jobs:
        if j["id"] in seen:
            continue
        if not title_ok(j["title"]):
            continue
        if not location_ok(j["location"]):
            continue
        if not is_recent(j["posted"], DAYS_BACK):
            continue
        score, hits = score_job(j)
        if score < MIN_SCORE:
            continue
        j["score"] = score
        j["keyword_hits"] = ", ".join(hits)
        flag, certified, wage = h1b_info(j["company"])
        j["h1b_sponsor"] = flag
        j["h1b_certified"] = certified
        j["h1b_median_wage"] = wage
        matches.append(j)
        seen.add(j["id"])

    matches.sort(key=lambda x: x["score"], reverse=True)

    today = dt.date.today().isoformat()
    out_path = OUTPUT_DIR / f"job_matches_{today}.csv"
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["score", "h1b_sponsor", "h1b_certified", "h1b_median_wage",
                    "company", "title", "location", "posted",
                    "keyword_hits", "url"])
        for j in matches:
            w.writerow([j["score"], j["h1b_sponsor"], j["h1b_certified"],
                        j["h1b_median_wage"], j["company"].title(),
                        j["title"], j["location"], j["posted"],
                        j["keyword_hits"], j["url"]])

    save_seen(seen)
    print(f"\n{len(matches)} new matches written to {out_path}", file=sys.stderr)
    return len(matches)


if __name__ == "__main__":
    main()
