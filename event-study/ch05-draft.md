# Chapter 5. Market Index Alignment: design draft

Status: DRAFT, not final. Defaults for the five open questions are applied (section 8); change any of them and this revises.
Series fetch, calendar and alignment are built on the defaults (section 10). Nothing is wired into the pages or event files yet. Section 6 records what was and was not checked. Section 9 lists what changed after the review from the Chapter 3 and 4 session.

## 1. Scope

One extra line on the event chart: the KOSPI index, aligned to the same trading days as the other four lines. Chapter 5 aligns the index and publishes the trading-day calendar and the t = 0 rule that other chapters read. It does not compute abnormal returns.

## 2. The index

- KOSPI only. Daily close in index points, price only.
- No dividends, no total return. The page says so.
- KOSDAQ is out of v1.
- Funding cost is not a line at all.

## 3. The series and the calendar

- One cached file, `kospi_daily.json`, one row per KRX trading day, 2022-10-01 to 2026-12-31 (the end is a target; rows exist up to the last completed session). The start is early on purpose: with it, the [-120, -21] estimation window is full for any event from 2023-03-28 on, which is before the bond data begins (the Chapter 3 session gives its start as 2024-04-08; that date is not in this repository). The first draft started at 2024-01-01, which left events before 2024-06-28 with a truncated estimation window.
- Appended nightly with the bond fetch. History is never rewritten. Widening the start backward only adds earlier rows.
- Writes are atomic (temporary file, then rename), so a reader never sees a half-written file and a crash cannot damage the stored history.
- Append completed sessions only. A same-day row fetched before the close may be a partial bar.
- The KOSPI series defines the trading-day calendar. Bond dates align to it by trading-day index, not calendar date.
- Chapter 5 owns the calendar and the t = 0 rule, and publishes the calendar as `kospi_calendar.json`: one row per calendar date from the first to the last series date, `{date, is_trading_day}`. It is false for weekends and market holidays. Dates after the last row are not listed, because future holidays are not known from this source. Other chapters read this file and do not define their own.
- Not in the calendar: `bond_data_present`. It needs the bond dates, which are not in this repository (see section 6 for what the two events' own date lists show).

## 4. The window

- t = 0 is the event date. If it is not a trading day, t = 0 moves to the next trading day. Both dates are recorded, and `t0.moved` says whether it moved.
- An event dated before the series start is `rejected`. Whether its own date was a trading day is unknown, so "the next trading day" would be a guess.
- Event window [-20, +20], 41 trading days, matching Chapter 1's coverage rule so all four lines cover the same days.
- Estimation window [-120, -21], 100 trading days, aligned now for later market-model work. No abnormal returns are computed here. Missing estimation days are recorded but do not change the status.
- Total span per event: t = -120 to t = +20, 141 trading days.
- No interpolation, ever. A missing close is `null`, listed, and the alignment is marked partial. A window day outside the series bounds counts as missing, so an event whose +20 has not happened yet stays partial and is re-evaluated as the series grows. A missing close at t = 0 fails the alignment.

## 5. Display

Chapter 5 stores the numbers and the rule. How they are drawn belongs to the display chapter.

- Raw closes are always stored.
- The rebase rule is stored with every record: `rebased(t) = 100 * close(t) / close(-1)`. The rebased values are also written to `kospi_alignment.json` as a convenience. Whether to plot the rebased line, and on which axis, is the display chapter's decision. The first draft claimed that rebasing lets spreads in basis points and the index share one view. That is not established: the two have different units, and the rebased index can move several points in a day (event 1 is +6.3 at t = +1).
- The default chart range suggested here is [-10, +10], with the full [-20, +20] one click away. Coverage is always 20.
- The card shows the raw closes at t = -1 and t = 0.
- If the close at t = -1 is `null`, no rebased line exists and the alignment is at least partial.
- The page label reads "KOSPI, price index, no dividends" plus the source label from section 6.

## 6. Source and the KRX access check

Target source: the KRX index service (`krx.index.kospi`). Build source until that is confirmed: a public display source, labelled as such.

What is established in this repository:

- Nothing here uses a KRX `AUTH_KEY` or the `krx.index.kospi` endpoint. The existing stock-price code (`build_divergence.py`) reads Naver `fchart` closes, although the page note calls them "KRX closes".
- Naver `fchart` serves KOSPI with `symbol=KOSPI`. With `count=1200` it returns daily rows back to 2022-01-03, so the series bounds in section 3 are covered. The last row can be the current day, so the nightly job does not trust it before the close.
- Index closes carry decimals (`2525.69`). The existing parser regex in `build_divergence.py` expects an integer close (`(\d+)`), so it would drop them. The index fetch has its own parser.

What is not established:

- Whether the existing KRX approval covers the index service. KRX approves each API service separately, and the link on file is described as the bond market service, so coverage is probably not there. That description comes from the earlier discussion. It is not recorded anywhere in this repository.
- No KRX call has been made and no key has been looked at in this work.

The check, in order:

1. Look at the approved-service list in the KRX portal account. This needs no key value.
2. Only if the index service is listed, call `krx.index.kospi` for `20240102` through the key channel that already exists.
3. On a 403 or an unauthorised-service error, stop and report. Do not apply for the index service and do not create a new key silently.

Switching to KRX: build from Naver now, labelled "Naver Finance (display source, not an official KRX series)". After KRX access is confirmed, fetch KRX for the full history and switch only if every overlapping date matches to 2 decimals. Any mismatch is listed and blocks the switch.

Risk: the Naver endpoint is unofficial and has no stated service guarantee. A format change would break the nightly append, so the job fails loudly and never writes a partial row.

Checks run on the built series (2026-11-30):

- 1015 rows, 2022-10-04 to 2026-11-27, no null closes, no weekend rows. The 307 rows added by the earlier start were checked against the 708 stored before: every stored row is unchanged. The calendar's trading days equal the series rows.
- The weekdays absent from the series look like Korean market holidays by eye. They were not checked against an official KRX calendar.
- The series is continuous. Three values I could check from memory match: the 2024-08-05 move of -8.77%, the +5.66% rally on 2023-11-06, and the 2023-12-28 close of 2655.28. I cannot verify the 2026 closes. They include large single-day moves (for example +17.91% on 2026-07-31 and -12.06% on 2026-03-04) and a fall from 9114.55 on 2026-06-22 to 4915.68 on 2026-11-27. These are what the source returns. The KRX cross-check in the switch rule above is where they get confirmed.
- Calendar cross-check against the two registered events' own `dates` lists (the only bond-side dates in this repository): every date in both lists is in the KOSPI calendar, so the KOSPI series has no gap over those spans. In the other direction, both events lack the same 16 trading days that KOSPI traded, 2026-10-21 to 2026-11-11. That is a bond-side gap, not a holiday. For `reg-20260917-g` the +20 day, 2026-10-21, is the first day of it. 2026-07-17 is absent from both the event dates and the KOSPI calendar, which points to a market holiday.

## 7. The record per event

Attached to the event in `validated_events.json` once that file has an owner (section 9):

| Field | Content |
|---|---|
| index | `KOSPI` |
| source, source_endpoint, retrieved_on | where the numbers came from and when |
| price_only | `true` |
| series_bounds | first and last date in `kospi_daily.json` |
| t0 | `event_date`, `t0_date` (the t = 0 trading date used) and `moved` (`true` if they differ, `null` if t = 0 could not be placed) |
| event_window, estimation_window | date ranges for [-20, +20] and [-120, -21] |
| trading_days_present, missing_days | counts and the list of missing days |
| close_t_minus_1, close_t0 | raw closes |
| rebase_rule | `100 * close(t) / close(-1)` |
| alignment_status | `done`, `partial` or `rejected` |
| alignment_log | step-by-step log of how t = 0 and each window were resolved |

Status meanings:

- `done`: all 41 event-window closes present.
- `partial`: at least one event-window close is `null` or outside the series bounds, and the t = 0 close is present.
- `rejected`: the t = 0 close is missing, the event is after the last cached row, or the event is before the series start.

`soft anchor` is no longer a status. Whether t = 0 moved is a separate fact, so `t0.moved` carries it and an event can be, for example, `partial` and moved at once without either hiding the other.

## 8. The five questions, with the defaults applied

| # | Question | Default applied |
|---|---|---|
| 1 | Event window | Coverage [-20, +20]; chart suggested at [-10, +10] by default |
| 2 | Estimation window | 100 trading days, [-120, -21] |
| 3 | Rebase or second axis | Raw closes and the rebase rule are stored; axis choice is left to the display chapter |
| 4 | If KRX fails | Naver as the labelled display source until KRX is confirmed |
| 5 | KOSDAQ | Out of v1 |

## 9. Open items

Applied after the review from the Chapter 3 and 4 session (each point was checked against the repository first):

- Status vocabulary is `done`, `partial`, `rejected`, plus `t0.moved`. This replaces the four-status list and the precedence rule.
- The series starts 2022-10-01 instead of 2024-01-01.
- Section 5 stores raw closes and the rule and leaves the axis to the display chapter.
- Chapter 5 owns the calendar and t = 0 rule and publishes `kospi_calendar.json`.

Assumption for `validated_events.json`, which does not exist in this repository yet: one chapter owns the file, each chapter writes only its own keyed section (`index` for this chapter), and every write is atomic. The Chapter 3 session proposes that Chapter 2 is the owner. Nobody has confirmed that here. Until the file exists, the records sit in `kospi_alignment.json`.

Still open:

- Who owns `validated_events.json` and when it is created.
- Chapter 1's coverage rule is quoted from the earlier draft. It is not in this repository, so the 41-day match is not checked here.
- The KRX portal check in section 6 needs someone with the portal account.
- `bond_data_present` for the calendar needs the bond dates. Per event it could be derived from each event's `dates` list; as a calendar column it needs the bond data itself.

## 10. What is built

| File | Does |
|---|---|
| `fetch_kospi.py` | Fetches the Naver KOSPI series, parses decimal closes, and writes `kospi_daily.json` and `kospi_calendar.json`. Append-only: a stored row is never rewritten and a mismatch is reported. A same-day row is skipped until 16:00 KST. A parse failure or empty response exits without writing. |
| `kospi_daily.json` | The cached series: 1015 rows, 2022-10-04 to 2026-11-27, with source metadata. |
| `kospi_calendar.json` | The trading-day calendar: `{date, is_trading_day}` for every date in that span. Derived from the series and rebuilt each run. |
| `align_kospi.py` | Aligns an event date: resolves t = 0, both windows, missing days, raw closes at t = -1 and t = 0, the status and the log. Returns the section 7 record and the rebased line. `--self-test` runs the built-in checks. |
| `align_events.py` | Aligns every event in `registered_events.json` (read-only) and writes `kospi_alignment.json`: the section 7 record plus the rebased line, per event id. |
| `kospi_alignment.json` | Output of the above. Both registered events (2026-09-04 and 2026-09-17) are `done`, 41 of 41 closes, `t0.moved` false. |
| `jsonio.py` | The atomic write used by the three scripts that write files. |

Not built yet:

- Writing the record into an event file. The records sit in `kospi_alignment.json` until the open item above is decided; no event file was changed.
- The chart line and card on the pages.
- The nightly job. This repository has no nightly bond-fetch workflow (only register, publish and a weekly self-test), so there was nothing to append to. Run `fetch_kospi.py` then `align_events.py`.
- `bond_data_present` (section 3).
- The KRX access check and the switch to KRX.

Behaviour worth knowing:

- An event whose +20 has not happened yet is `partial` with the missing days listed, never filled in. Re-running the alignment after the series grows moves it to `done`.
- An event dated after the last cached row, or before the first, is `rejected`.
