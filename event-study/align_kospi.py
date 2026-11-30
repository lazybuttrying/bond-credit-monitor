#!/usr/bin/env python3
"""Align an event date to the cached KOSPI series (Chapter 5).

Implements ch05-draft.md sections 3, 4, 5 and 7. Pure alignment and display
values: no abnormal returns are computed here.

alignment_status is one of done, partial, rejected. Whether t = 0 was moved to
the next trading day is the separate boolean t0.moved (null when t = 0 could not
be placed).

    python3 align_kospi.py 2026-09-04          # print the record for one date
    python3 align_kospi.py --self-test         # run the built-in checks
"""
import bisect
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SERIES = os.path.join(HERE, "kospi_daily.json")

EVENT_WINDOW = (-20, 20)         # 41 trading days, matches Chapter 1 coverage
ESTIMATION_WINDOW = (-120, -21)  # 100 trading days
REBASE_RULE = "100 * close(t) / close(-1)"


def load_series(path=SERIES):
    with open(path) as f:
        doc = json.load(f)
    return doc["meta"], [r["date"] for r in doc["rows"]], [r["close"] for r in doc["rows"]]


def _window(dates, closes, idx0, lo, hi):
    """Closes for t in [lo, hi]. No interpolation: outside the series or a
    null close is a missing day."""
    present, missing, by_t = 0, [], {}
    for t in range(lo, hi + 1):
        i = idx0 + t
        if i < 0 or i >= len(dates):
            by_t[t] = None
            missing.append({"t": t, "date": None, "reason": "outside series bounds"})
        elif closes[i] is None:
            by_t[t] = None
            missing.append({"t": t, "date": dates[i], "reason": "null close"})
        else:
            by_t[t] = closes[i]
            present += 1
    return present, missing, by_t


def align(event_date, meta, dates, closes, window=None):
    """Return the per-event record (ch05-draft.md section 7) and the raw event
    window closes. `window` is only for the self-test."""
    log = []
    bounds = meta["series_bounds"]
    rec = {
        "index": meta["index"],
        "source": meta["source"],
        "source_endpoint": meta["source_endpoint"],
        "retrieved_on": meta["retrieved_on"],
        "price_only": True,
        "series_bounds": {"first_date": bounds["first_date"], "last_date": bounds["last_date"]},
        "rebase_rule": REBASE_RULE,
    }

    # t = 0: the event date, or the next trading day if it is not one.
    # An event dated before the series cannot be placed: whether its own date was
    # a trading day is unknown, so "the next trading day" would be a guess.
    if event_date < dates[0]:
        log.append(f"event date {event_date} is before the first series date "
                   f"{dates[0]}; t = 0 cannot be placed")
        rec.update(t0={"event_date": event_date, "t0_date": None, "moved": None},
                   alignment_status="rejected", alignment_log=log)
        return rec, {}
    idx0 = bisect.bisect_left(dates, event_date)
    if idx0 >= len(dates):
        log.append(f"event date {event_date} is after the last series date "
                   f"{dates[-1]}; t = 0 is not in the series yet")
        rec.update(t0={"event_date": event_date, "t0_date": None, "moved": None},
                   alignment_status="rejected", alignment_log=log)
        return rec, {}
    t0_date = dates[idx0]
    moved = t0_date != event_date
    if moved:
        log.append(f"{event_date} is not a trading day; t = 0 moved to the next "
                   f"trading day {t0_date}")
    else:
        log.append(f"{event_date} is a trading day; t = 0")

    elo, ehi = window or EVENT_WINDOW
    slo, shi = ESTIMATION_WINDOW
    e_present, e_missing, e_closes = _window(dates, closes, idx0, elo, ehi)
    s_present, s_missing, _ = _window(dates, closes, idx0, slo, shi)

    def date_at(t):
        i = idx0 + t
        return dates[i] if 0 <= i < len(dates) else None

    close_m1, close_0 = e_closes.get(-1), e_closes.get(0)
    log.append(f"event window [{elo}, {ehi}]: {e_present} of {ehi - elo + 1} closes present")
    log.append(f"estimation window [{slo}, {shi}]: {s_present} of {shi - slo + 1} closes present "
               f"(recorded only, does not change the status)")
    if close_m1 is None:
        log.append("close at t = -1 is missing; no rebased line can be drawn")

    if close_0 is None:
        status = "rejected"
        log.append("close at t = 0 is missing; alignment fails")
    elif e_missing:
        status = "partial"
        log.append(f"{len(e_missing)} event-window day(s) missing; marked partial")
    else:
        status = "done"
        log.append("all event-window closes present; done")

    # Status says whether the closes are all there. Whether t = 0 was moved is a
    # separate fact, kept in t0.moved, so neither hides the other.
    rec.update(
        t0={"event_date": event_date, "t0_date": t0_date, "moved": moved},
        event_window={"t": [elo, ehi], "from": date_at(elo), "to": date_at(ehi)},
        estimation_window={"t": [slo, shi], "from": date_at(slo), "to": date_at(shi)},
        trading_days_present={"event": e_present, "estimation": s_present},
        missing_days={"event": e_missing, "estimation": s_missing},
        close_t_minus_1=close_m1,
        close_t0=close_0,
        alignment_status=status,
        alignment_log=log,
    )
    return rec, e_closes


def rebase(e_closes):
    """Display line: 100 at t = -1. None when the t = -1 close is missing."""
    base = e_closes.get(-1)
    if base is None:
        return {}
    return {t: round(100 * c / base, 4) for t, c in e_closes.items() if c is not None}


def _self_test():
    # Synthetic calendar: 200 trading days, one null close, 2024-style weekday dates.
    import datetime as dt
    d, dates = dt.date(2024, 1, 1), []
    while len(dates) < 200:
        if d.weekday() < 5 and not (d.month == 3 and d.day == 1):  # one holiday
            dates.append(d.isoformat())
        d += dt.timedelta(days=1)
    closes = [1000.0 + i for i in range(len(dates))]
    meta = {"index": "KOSPI", "source": "test", "source_endpoint": "test",
            "retrieved_on": "2026-01-01",
            "series_bounds": {"first_date": dates[0], "last_date": dates[-1]}}

    ev = dates[150]
    rec, c = align(ev, meta, dates, closes)
    assert rec["alignment_status"] == "done", rec
    assert rec["t0"]["moved"] is False
    assert rec["trading_days_present"] == {"event": 41, "estimation": 100}
    assert rec["close_t0"] == closes[150] and rec["close_t_minus_1"] == closes[149]
    assert rebase(c)[-1] == 100.0 and rebase(c)[0] == round(100 * closes[150] / closes[149], 4)

    # Non-trading day moves t = 0 forward and both dates are kept.
    rec, _ = align("2024-03-01", meta, dates, closes)
    assert rec["t0"]["event_date"] == "2024-03-01" and rec["t0"]["t0_date"] == "2024-03-04"
    # The event window is fully inside the series, so the closes are complete: the
    # status is done and the move shows only in t0.moved. The truncated estimation
    # window is recorded but does not change the status.
    assert rec["alignment_status"] == "done", rec
    assert rec["t0"]["moved"] is True
    assert rec["trading_days_present"]["event"] == 41
    assert rec["trading_days_present"]["estimation"] < 100

    # Too close to the series start: -20 is outside bounds, so partial.
    rec, _ = align(dates[10], meta, dates, closes)
    assert rec["alignment_status"] == "partial", rec
    assert rec["t0"]["moved"] is False
    assert rec["missing_days"]["event"][0]["reason"] == "outside series bounds"

    def next_saturday_after(iso):
        s = dt.date.fromisoformat(iso) + dt.timedelta(days=1)
        while s.weekday() != 5:
            s += dt.timedelta(days=1)
        return s.isoformat()

    # Weekend event date with a complete window: done, moved.
    wk = next_saturday_after(dates[100])
    rec, _ = align(wk, meta, dates, closes)
    assert rec["alignment_status"] == "done", rec
    assert rec["t0"]["moved"] is True and rec["t0"]["t0_date"] > wk

    # Moved AND partial: both facts survive, neither hides the other.
    wk = next_saturday_after(dates[190])
    rec, _ = align(wk, meta, dates, closes)
    assert rec["alignment_status"] == "partial", rec
    assert rec["t0"]["moved"] is True, rec["t0"]

    # An event dated before the series cannot be placed (not shifted to row 0).
    rec, _ = align("2023-12-29", meta, dates, closes)
    assert rec["alignment_status"] == "rejected" and rec["t0"]["t0_date"] is None
    assert rec["t0"]["moved"] is None

    # A null close inside the event window is listed, not interpolated: partial.
    bad = list(closes); bad[155] = None
    rec, c = align(dates[150], meta, dates, bad)
    assert rec["alignment_status"] == "partial"
    assert rec["missing_days"]["event"] == [{"t": 5, "date": dates[155], "reason": "null close"}]
    assert c[5] is None and 5 not in rebase(c)

    # A null close at t = 0 fails; a null at t = -1 gives no rebased line.
    bad = list(closes); bad[150] = None
    assert align(dates[150], meta, dates, bad)[0]["alignment_status"] == "rejected"
    bad = list(closes); bad[149] = None
    rec, c = align(dates[150], meta, dates, bad)
    assert rec["alignment_status"] == "partial" and rebase(c) == {}

    # +20 not yet reached: partial, never an invented value.
    rec, _ = align(dates[190], meta, dates, closes)
    assert rec["alignment_status"] == "partial"
    assert all(m["reason"] == "outside series bounds" for m in rec["missing_days"]["event"])

    # Event after the series end cannot resolve t = 0.
    rec, _ = align("2030-01-01", meta, dates, closes)
    assert rec["alignment_status"] == "rejected" and rec["t0"]["moved"] is None
    assert {align(d, meta, dates, closes)[0]["alignment_status"]
            for d in (dates[150], dates[10], "2030-01-01")} <= {"done", "partial", "rejected"}
    print("self-test ok")


def main(argv):
    if argv[1:] == ["--self-test"]:
        return _self_test()
    if len(argv) != 2:
        sys.exit(__doc__)
    meta, dates, closes = load_series()
    rec, e_closes = align(argv[1], meta, dates, closes)
    print(json.dumps(rec, ensure_ascii=False, indent=1))
    line = rebase(e_closes)
    if line:
        print("rebased (t: value):", {t: line[t] for t in (-1, 0, 1) if t in line})


if __name__ == "__main__":
    main(sys.argv)
