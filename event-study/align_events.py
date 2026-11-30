#!/usr/bin/env python3
"""Align every registered event to the cached KOSPI series (Chapter 5).

Reads ../registered_events.json (read-only) and kospi_daily.json, and writes
kospi_alignment.json: one section 7 record per event plus the rebased display
line. It does not modify any event file. Where the record finally lives
(validated_events.json or elsewhere) is an open item in ch05-draft.md.

Run it after fetch_kospi.py. It is deterministic for a given pair of inputs, so
re-running after the series grows moves a `partial` event to `done` once its +20
trading day has a close.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # import the sibling module however the script is launched

from align_kospi import align, load_series, rebase  # noqa: E402
from jsonio import write_atomic  # noqa: E402

EVENTS = os.path.join(HERE, os.pardir, "registered_events.json")
OUT = os.path.join(HERE, "kospi_alignment.json")


def event_date(ev):
    """The event day: the 'Event' marker on the event's chart, else date_label."""
    for m in ev.get("markers", []):
        if m.get("label_en") == "Event":
            return m["date"]
    return ev["date_label"]


def main():
    meta, dates, closes = load_series()
    with open(EVENTS) as f:
        events = json.load(f)

    out = {}
    for ev in events:
        rec, e_closes = align(event_date(ev), meta, dates, closes)
        if event_date(ev) != ev["date_label"]:
            rec["alignment_log"].append(
                f"note: Event marker date {event_date(ev)} differs from "
                f"date_label {ev['date_label']}; the marker date was used")
        out[ev["id"]] = {
            "record": rec,
            "rebased": {str(t): v for t, v in rebase(e_closes).items()},
        }

    write_atomic(OUT, json.dumps(
        {"index": meta["index"], "price_only": True,
         "source_series": "kospi_daily.json", "events": out},
        ensure_ascii=False, indent=1) + "\n")

    for eid, v in out.items():
        r = v["record"]
        print(f"{eid}  t0={r['t0']['t0_date']}  status={r['alignment_status']}  "
              f"event days={r['trading_days_present']['event']}/41  "
              f"close(-1)={r['close_t_minus_1']}  close(0)={r['close_t0']}")


if __name__ == "__main__":
    sys.exit(main())
