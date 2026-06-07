#!/usr/bin/env python3
"""
send_email.py — emails the day's job matches as a formatted summary + CSV attachment.

Reads credentials from environment variables (set as GitHub Actions secrets, or
exported locally). NEVER hardcode your password here.

Required env vars:
  GMAIL_USER       the sending Gmail address (can be your own)
  GMAIL_APP_PASSWORD  a Gmail *app password* (16 chars, no spaces) — NOT your
                      normal password. Create one at:
                      https://myaccount.google.com/apppasswords
                      (requires 2-Step Verification enabled)
  EMAIL_TO         recipient address (defaults to ydana609@gmail.com)

Usage:
  python send_email.py [path/to/job_matches_YYYY-MM-DD.csv]
If no path is given, it picks today's file in JOB_OUTPUT_DIR (or cwd).
"""

import csv
import datetime as dt
import os
import smtplib
import sys
from email.message import EmailMessage
from pathlib import Path

OUTPUT_DIR = Path(os.environ.get("JOB_OUTPUT_DIR", "."))
EMAIL_TO = os.environ.get("EMAIL_TO", "ydana609@gmail.com")


def find_today_csv():
    today = dt.date.today().isoformat()
    p = OUTPUT_DIR / f"job_matches_{today}.csv"
    return p if p.exists() else None


def read_matches(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def build_html(rows, date_str):
    if not rows:
        return f"<p>No new job matches found for {date_str}.</p>"

    head = (
        "<p>{n} new matches for {d}, ranked by relevance to your profile "
        "(distributed systems / cloud infra / SDK / RBAC / Azure-Spark).</p>"
        "<table cellpadding='6' cellspacing='0' border='1' "
        "style='border-collapse:collapse;font-family:sans-serif;font-size:13px'>"
        "<tr style='background:#f0f0f0'>"
        "<th>Score</th><th>H1B</th><th>Certified</th><th>Median wage</th>"
        "<th>Company</th><th>Title</th><th>Location</th><th>Link</th></tr>"
    ).format(n=len(rows), d=date_str)

    body = []
    for r in rows:
        wage = r.get("h1b_median_wage", "")
        wage = f"${int(wage):,}" if wage.isdigit() else ""
        body.append(
            "<tr>"
            f"<td align='center'>{r.get('score','')}</td>"
            f"<td align='center'>{r.get('h1b_sponsor','')}</td>"
            f"<td align='center'>{r.get('h1b_certified','')}</td>"
            f"<td align='right'>{wage}</td>"
            f"<td>{r.get('company','')}</td>"
            f"<td>{r.get('title','')}</td>"
            f"<td>{r.get('location','')}</td>"
            f"<td><a href='{r.get('url','')}'>open</a></td>"
            "</tr>"
        )
    return head + "".join(body) + "</table>"


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else find_today_csv()
    date_str = dt.date.today().isoformat()

    user = os.environ.get("GMAIL_USER")
    pw = os.environ.get("GMAIL_APP_PASSWORD")
    if not user or not pw:
        sys.exit("Set GMAIL_USER and GMAIL_APP_PASSWORD env vars (app password).")

    rows = read_matches(path) if path and path.exists() else []

    msg = EmailMessage()
    msg["Subject"] = (f"[Job Crawl] {len(rows)} new matches — {date_str}"
                      if rows else f"[Job Crawl] No new matches — {date_str}")
    msg["From"] = user
    msg["To"] = EMAIL_TO
    msg.set_content(
        f"{len(rows)} new job matches for {date_str}. "
        "See the attached CSV (HTML view requires a rich email client)."
    )
    msg.add_alternative(build_html(rows, date_str), subtype="html")

    if path and path.exists():
        msg.add_attachment(path.read_bytes(), maintype="text",
                           subtype="csv", filename=path.name)

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
        s.login(user, pw)
        s.send_message(msg)

    print(f"Emailed {len(rows)} matches to {EMAIL_TO}")


if __name__ == "__main__":
    main()
