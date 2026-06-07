#!/usr/bin/env python3
"""
custom_fetchers.py — fetchers for companies that run their own career sites
instead of a standard ATS (Greenhouse/Lever/Ashby).

IMPORTANT — read this:
These use each company's INTERNAL, UNDOCUMENTED endpoints (the same ones their
own career pages call). They are not public, supported APIs. That means:
  - They can change shape or break without notice.
  - They may rate-limit or block non-browser clients.
  - Treat them as best-effort. The reliable backbone of your crawl is the
    Greenhouse/Lever/Ashby fetchers in crawler.py.

Each fetcher is wrapped so one failing never breaks the whole run. Every fetcher
returns the same normalized dict shape the main crawler expects:
  company, title, location, url, posted, description, id

If a company blocks these or changes them, the cleanest durable fallback is the
official board if they ever migrate to one, or applying directly. Do NOT route
these through LinkedIn/Indeed scraping — that violates their ToS.
"""

import datetime as dt
import re
import time

import requests

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/124.0 Safari/537.36"),
    "Accept": "application/json",
    "Content-Type": "application/json",
}


def _post(url, payload, **kw):
    try:
        r = requests.post(url, json=payload, headers=HEADERS, timeout=20, **kw)
        if r.status_code == 200:
            return r.json()
    except (requests.RequestException, ValueError):
        pass
    return None


def _get(url, params=None):
    try:
        r = requests.get(url, params=params, headers=HEADERS, timeout=20)
        if r.status_code == 200:
            return r.json()
    except (requests.RequestException, ValueError):
        pass
    return None


def _strip(html):
    return re.sub(r"<[^>]+>", " ", html or "")


# --- Amazon (amazon.jobs internal search.json) ------------------------------
def fetch_amazon(query="software development engineer"):
    data = _get("https://www.amazon.jobs/en/search.json", params={
        "base_query": query,
        "country": "USA",
        "sort": "recent",
        "result_limit": 100,
    })
    if not data:
        return []
    out = []
    for j in data.get("jobs", []):
        out.append({
            "company": "amazon",
            "title": j.get("title", ""),
            "location": j.get("location", "") or j.get("normalized_location", ""),
            "url": "https://www.amazon.jobs" + j.get("job_path", ""),
            "posted": j.get("posted_date", ""),
            "description": _strip(j.get("description", "") + " "
                                  + j.get("basic_qualifications", "")),
            "id": f"amzn:{j.get('id_icims') or j.get('id')}",
        })
    return out


# --- Google (careers.google.com internal API v3) ----------------------------
def fetch_google(query="software engineer"):
    data = _get("https://careers.google.com/api/v3/search/", params={
        "q": query,
        "location": "United States",
        "sort_by": "date",
        "page_size": 100,
    })
    if not data:
        return []
    out = []
    for j in data.get("jobs", []):
        locs = ", ".join(l.get("display", "") for l in j.get("locations", []))
        out.append({
            "company": "google",
            "title": j.get("title", ""),
            "location": locs,
            "url": "https://careers.google.com/jobs/results/"
                   + str(j.get("id", "")).split("/")[-1],
            "posted": j.get("publish_date", ""),
            "description": _strip(j.get("description", "")),
            "id": f"goog:{j.get('id')}",
        })
    return out


# --- Uber (uber.com internal jobs search) -----------------------------------
def fetch_uber(query="software engineer"):
    data = _post("https://www.uber.com/api/loadSearchJobsResults?localeCode=en", {
        "params": {"query": query, "location": [
            {"country": "USA"}]},
        "page": 0,
        "limit": 100,
    })
    if not data:
        return []
    results = (data.get("data") or {}).get("results", [])
    out = []
    for j in results:
        out.append({
            "company": "uber",
            "title": j.get("title", ""),
            "location": ", ".join(
                loc.get("city", "") for loc in j.get("allLocations", [])
            ) or (j.get("location") or {}).get("city", ""),
            "url": f"https://www.uber.com/global/en/careers/list/{j.get('id')}/",
            "posted": j.get("creationDate", ""),
            "description": _strip(j.get("description", "")),
            "id": f"uber:{j.get('id')}",
        })
    return out


# --- TikTok / ByteDance (careers.tiktok.com internal API) -------------------
def fetch_tiktok(keyword="software engineer"):
    data = _post("https://careers.tiktok.com/api/v1/search/job/posts"
                 "?keyword=" + requests.utils.quote(keyword), {
        "keyword": keyword,
        "limit": 100,
        "offset": 0,
        "job_category_id_list": [],
        "location_code_list": ["CT_US"],  # United States
    })
    if not data:
        return []
    posts = ((data.get("data") or {}).get("job_post_list", []))
    out = []
    for j in posts:
        city = ", ".join(c.get("name", "") for c in j.get("city_list", []))
        out.append({
            "company": "tiktok",
            "title": j.get("title", ""),
            "location": city,
            "url": f"https://careers.tiktok.com/position/{j.get('id')}/detail",
            "posted": "",  # epoch in publish_time if present
            "description": _strip(j.get("description", "")
                                  + " " + j.get("requirement", "")),
            "id": f"ttk:{j.get('id')}",
        })
    return out


# --- Microsoft (gcsservices careers API) ------------------------------------
def fetch_microsoft(query="software engineer"):
    data = _get("https://gcsservices.careers.microsoft.com/search/api/v1/search",
                params={
                    "q": query,
                    "lc": "United States",
                    "l": "en_us",
                    "pg": 1,
                    "pgSz": 100,
                    "o": "Recent",
                })
    if not data:
        return []
    result = (data.get("operationResult") or {}).get("result", {})
    jobs = result.get("jobs", [])
    out = []
    for j in jobs:
        out.append({
            "company": "microsoft",
            "title": j.get("title", ""),
            "location": (j.get("properties") or {}).get("primaryLocation", ""),
            "url": f"https://jobs.careers.microsoft.com/global/en/job/{j.get('jobId')}",
            "posted": j.get("postingDate", ""),
            "description": _strip((j.get("properties") or {}).get("description", "")),
            "id": f"msft:{j.get('jobId')}",
        })
    return out


# --- Meta (metacareers GraphQL) ---------------------------------------------
def fetch_meta(query="software engineer"):
    # Meta's GraphQL requires a doc_id that rotates; this is best-effort and the
    # most likely of the set to need maintenance. Returns [] gracefully if so.
    data = _post("https://www.metacareers.com/graphql", {
        "variables": {"search_input": {
            "q": query, "divisions": [], "offices": ["United States"],
        }},
        "doc_id": "0",  # placeholder; update from a browser network capture
    })
    if not data:
        return []
    try:
        results = data["data"]["job_search"]
    except (KeyError, TypeError):
        return []
    out = []
    for j in results:
        out.append({
            "company": "meta",
            "title": j.get("title", ""),
            "location": ", ".join(j.get("locations", [])),
            "url": f"https://www.metacareers.com/jobs/{j.get('id')}/",
            "posted": "",
            "description": _strip(j.get("description", "")),
            "id": f"meta:{j.get('id')}",
        })
    return out


CUSTOM_FETCHERS = {
    "amazon": fetch_amazon,
    "google": fetch_google,
    "uber": fetch_uber,
    "tiktok": fetch_tiktok,
    "microsoft": fetch_microsoft,
    "meta": fetch_meta,
}


def fetch_all_custom(enabled=None):
    """Run each enabled custom fetcher in isolation. One failing won't stop
    the others. `enabled` is a list of keys from CUSTOM_FETCHERS; None = all."""
    enabled = enabled or list(CUSTOM_FETCHERS)
    out = []
    for name in enabled:
        fn = CUSTOM_FETCHERS.get(name)
        if not fn:
            continue
        try:
            jobs = fn()
            print(f"  {name:14s} {len(jobs):4d} postings (custom)", flush=True)
            out.extend(jobs)
        except Exception as e:
            print(f"  {name:14s} FAILED ({e}) — skipping", flush=True)
        time.sleep(0.5)
    return out
