#!/usr/bin/env python3
"""Fetch and cache the KOSPI daily close series (Chapter 5, market index alignment).

Source: Naver Finance fchart. This is a labelled display source, not an official
KRX series. It is replaced by the KRX index service once access is confirmed
(see ch05-draft.md section 6).

Rules (ch05-draft.md sections 3 and 6):
  * one row per trading day, close in index points, price only
  * append-only: a stored row is never rewritten; a mismatch is reported
  * only completed sessions are appended (a same-day row fetched before the
    close can be a partial bar)
  * a parse failure or an empty response fails loudly and writes nothing
"""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "kospi_daily.json")

ENDPOINT = ("https://fchart.stock.naver.com/sise.nhn?symbol=KOSPI"
            "&timeframe=day&count=1200&requestType=0")
# The start leaves room for the estimation window (120 trading days before the
# earliest bond date, 2024-04-08, is late October 2023). The end is only a bound.
BOUNDS = ("2023-01-01", "2026-12-31")
KST = timezone(timedelta(hours=9))
CLOSE_CUTOFF_HOUR = 16  # KRX closes 15:30 KST; wait until 16:00 to trust the bar

ROW = re.compile(
    r'item data="(\d{8})\|([\d.]+)\|([\d.]+)\|([\d.]+)\|([\d.]+)\|(\d+)"')


def fetch_rows():
    raw = subprocess.run(
        ["curl", "-sL", "--max-time", "30", ENDPOINT],
        capture_output=True, check=True).stdout.decode("euc-kr", "ignore")
    rows = {}
    for m in ROW.finditer(raw):
        d = m.group(1)
        iso = f"{d[:4]}-{d[4:6]}-{d[6:]}"
        close = float(m.group(5))
        rows[iso] = close if close > 0 else None  # a zero close is a missing close
    if not rows:
        sys.exit("fetch_kospi: no rows parsed, the source format may have changed")
    return rows


def session_complete(iso, now):
    today = now.strftime("%Y-%m-%d")
    if iso < today:
        return True
    if iso > today:
        return False
    return now.hour >= CLOSE_CUTOFF_HOUR


def main():
    now = datetime.now(KST)
    fetched = fetch_rows()

    if os.path.exists(OUT):
        with open(OUT) as f:
            doc = json.load(f)
        stored = {r["date"]: r["close"] for r in doc["rows"]}
    else:
        stored = {}

    lo, hi = BOUNDS
    mismatches, added = [], []
    for iso in sorted(fetched):
        if not (lo <= iso <= hi):
            continue
        if iso in stored:
            if stored[iso] != fetched[iso]:
                mismatches.append((iso, stored[iso], fetched[iso]))
            continue  # history is never rewritten
        if not session_complete(iso, now):
            continue
        stored[iso] = fetched[iso]
        added.append(iso)

    if not stored:
        sys.exit("fetch_kospi: nothing to store inside the series bounds")

    rows = [{"date": d, "close": stored[d]} for d in sorted(stored)]
    doc = {
        "meta": {
            "index": "KOSPI",
            "source": "Naver Finance fchart (display source, not an official KRX series)",
            "source_endpoint": ENDPOINT.split("?")[0] + "?symbol=KOSPI",
            "retrieved_on": now.strftime("%Y-%m-%d"),
            "price_only": True,
            "unit": "index points",
            "series_bounds": {"target": list(BOUNDS),
                              "first_date": rows[0]["date"],
                              "last_date": rows[-1]["date"]},
            "calendar_note": "the dates in this file are the trading-day calendar",
        },
        "rows": rows,
    }
    with open(OUT, "w") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
        f.write("\n")

    print(f"rows={len(rows)} first={rows[0]['date']} last={rows[-1]['date']} "
          f"added={len(added)}")
    null_days = [r["date"] for r in rows if r["close"] is None]
    if null_days:
        print("null closes:", ", ".join(null_days))
    for iso, old, new in mismatches:
        print(f"WARNING stored {iso} close {old} differs from source {new}; "
              f"stored value kept", file=sys.stderr)


if __name__ == "__main__":
    main()
