#!/usr/bin/env python3
"""
build_h1b_lookup.py — one-time-per-quarter prep step.

The DOL Office of Foreign Labor Certification publishes LCA (H-1B) disclosure
data as large quarterly Excel files. They are NOT a queryable API, so the
crawler shouldn't fetch them daily. Instead, run this once per quarter:

  1. Download the latest "LCA Disclosure Data" .xlsx from:
       https://www.dol.gov/agencies/eta/foreign-labor/performance
     (file is typically named like LCA_Disclosure_Data_FY2026_Q2.xlsx)
  2. Run:  python build_h1b_lookup.py LCA_Disclosure_Data_FY2026_Q2.xlsx
  3. It writes h1b_sponsors.csv — a compact employer -> stats lookup that
     crawler.py reads to give real sponsorship counts.

Output columns: employer_norm, certified, denied, total, median_wage

Only certified LCAs count as evidence of active sponsorship. Wage is the
median of annualized prevailing wages, useful as a rough comp signal.
"""

import csv
import re
import sys
from collections import defaultdict

try:
    import openpyxl
except ImportError:
    sys.exit("Need openpyxl: pip install openpyxl")


def normalize_employer(name: str) -> str:
    """Collapse 'Amazon.com Services LLC', 'AMAZON WEB SERVICES, INC.' -> 'amazon'
    enough to match the company tokens used in the crawler. Conservative:
    strips common suffixes and punctuation, lowercases."""
    if not name:
        return ""
    n = name.lower()
    n = re.sub(r"[.,]", " ", n)
    n = re.sub(r"\b(inc|llc|corp|corporation|co|ltd|limited|services|"
               r"technologies|technology|usa|com|group|holdings)\b", " ", n)
    n = re.sub(r"\s+", " ", n).strip()
    return n


# Column-name candidates vary slightly between fiscal years; match flexibly.
COL_CANDIDATES = {
    "employer": ["employer_name", "employer name"],
    "status":   ["case_status", "case status"],
    "wage":     ["wage_rate_of_pay_from", "wage rate of pay from",
                 "annual_salary_from"],
    "wage_unit":["wage_unit_of_pay", "wage unit of pay", "pay_unit_of_pay"],
}


def find_col(header, key):
    norm = [str(h).strip().lower() if h else "" for h in header]
    for cand in COL_CANDIDATES[key]:
        if cand in norm:
            return norm.index(cand)
    return None


def annualize(amount, unit):
    if amount is None:
        return None
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        return None
    u = (unit or "").strip().lower()
    return {
        "year": amount, "": amount,
        "hour": amount * 2080,
        "week": amount * 52,
        "bi-weekly": amount * 26, "biweekly": amount * 26,
        "month": amount * 12,
    }.get(u, amount)


def main(path):
    wb = openpyxl.load_workbook(path, read_only=True)
    ws = wb.active
    rows = ws.iter_rows(values_only=True)
    header = next(rows)

    ci = {k: find_col(header, k) for k in COL_CANDIDATES}
    if ci["employer"] is None or ci["status"] is None:
        sys.exit(f"Could not find employer/status columns. Header was:\n{header}")

    stats = defaultdict(lambda: {"certified": 0, "denied": 0,
                                 "total": 0, "wages": []})
    for row in rows:
        emp = normalize_employer(row[ci["employer"]] if ci["employer"] is not None else "")
        if not emp:
            continue
        status = str(row[ci["status"]] or "").strip().lower()
        s = stats[emp]
        s["total"] += 1
        if "certified" in status:        # 'Certified' or 'Certified - Withdrawn'
            s["certified"] += 1
        elif "denied" in status:
            s["denied"] += 1
        if ci["wage"] is not None:
            wu = row[ci["wage_unit"]] if ci["wage_unit"] is not None else "year"
            w = annualize(row[ci["wage"]], wu)
            if w and 30000 < w < 1_000_000:
                s["wages"].append(w)

    with open("h1b_sponsors.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["employer_norm", "certified", "denied", "total", "median_wage"])
        for emp, s in sorted(stats.items(), key=lambda kv: -kv[1]["certified"]):
            if s["certified"] == 0:
                continue
            wages = sorted(s["wages"])
            median = wages[len(wages) // 2] if wages else ""
            w.writerow([emp, s["certified"], s["denied"], s["total"],
                        int(median) if median else ""])

    print(f"Wrote h1b_sponsors.csv with {sum(1 for s in stats.values() if s['certified'])} sponsors")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python build_h1b_lookup.py <LCA_Disclosure_Data.xlsx>")
    main(sys.argv[1])
