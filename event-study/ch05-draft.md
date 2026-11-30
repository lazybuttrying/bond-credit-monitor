# Chapter 5. Market Index Alignment: design draft

Status: DRAFT, not final. Defaults for the five open questions are applied (section 8); change any of them and this revises.
Series fetch and alignment are built on the defaults (section 10). Nothing is wired into the pages or event files yet. Section 6 records what was and was not checked.

## 1. Scope

One extra line on the event chart: the KOSPI index, aligned to the same trading days as the other four lines. Chapter 5 only aligns and displays. It does not compute abnormal returns.

## 2. The index

- KOSPI only. Daily close in index points, price only.
- No dividends, no total return. The page says so.
- KOSDAQ is out of v1.
- Funding cost is not a line at all.

## 3. The series

- One cached file, `kospi_daily.json`, one row per KRX trading day, 2024-01-01 to 2026-12-31.
- Appended nightly with the bond fetch. History is never rewritten.
- The KOSPI series defines the trading-day calendar. Bond dates align to it by trading-day index, not calendar date.
- Append completed sessions only. A same-day row fetched before the close may be a partial bar.
- Calendar cross-check: any date with bond data but no KOSPI row is flagged as a calendar gap, because bonds only trade on KRX open days. A silent gap would shorten every window that spans it.

## 4. The window

- t = 0 is the event date. If it is not a trading day, t = 0 moves to the next trading day. Both dates are recorded.
- Event window [-20, +20], 41 trading days, matching Chapter 1's coverage rule so all four lines cover the same days.
- Estimation window [-120, -21], 100 trading days, aligned now for later market-model work. No abnormal returns are computed here.
- Total span per event: t = -120 to t = +20, 141 trading days.
- No interpolation, ever. A missing close is `null`, listed, and the alignment is marked partial. A window day outside the series bounds counts as missing, so an event whose +20 has not happened yet stays partial and is re-evaluated nightly as the series grows. A missing close at t = 0 fails the alignment.

## 5. Display

- Raw closes are always stored.
- The chart shows the line rebased to 100 at t = -1: `rebased(t) = 100 * close(t) / close(-1)`. Spreads in basis points and the index in points then share one view.
- The chart shows [-10, +10] by default with the full [-20, +20] one click away. Coverage is always 20.
- The card shows the raw closes at t = -1 and t = 0.
- If the close at t = -1 is `null`, no rebased line is drawn and the alignment is at least partial.
- The page label reads "KOSPI, price index, no dividends" plus the source label from section 6.

## 6. Source and the KRX access check

Target source: the KRX index service (`krx.index.kospi`). Build source until that is confirmed: a public display source, labelled as such.

What is established in this repository:

- Nothing here uses a KRX `AUTH_KEY` or the `krx.index.kospi` endpoint. The existing stock-price code (`build_divergence.py`) reads Naver `fchart` closes, although the page note calls them "KRX closes".
- Naver `fchart` serves KOSPI with `symbol=KOSPI`. A probe on 2026-11-30 with `count=1000` returned 1000 daily rows from 2022-10-27 to 2026-11-30, so the series bounds in section 3 are covered. The last row was the current day, so the nightly job must not trust it before the close.
- Index closes carry decimals (`2525.69`). The existing parser regex in `build_divergence.py` expects an integer close (`(\d+)`), so it would drop them. The index fetch needs its own parser.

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

- 708 rows, 2024-01-02 to 2026-11-27, no null closes, no weekend rows. The 51 weekdays absent from the series all look like Korean market holidays by eye. They were not checked against an official KRX calendar.
- The series is continuous. The only large move I could verify from memory, 2024-08-05 at -8.77%, matches. I cannot verify the 2026 closes. They include large single-day moves (for example +17.91% on 2026-07-31 and -12.06% on 2026-03-04) and a fall from 9114.55 on 2026-06-22 to 4915.68 on 2026-11-27. These are what the source returns. The KRX cross-check in the switch rule above is where they get confirmed.

## 7. The record per event

Attached to the event in `validated_events.json`:

| Field | Content |
|---|---|
| index | `KOSPI` |
| source, source_endpoint, retrieved_on | where the numbers came from and when |
| price_only | `true` |
| series_bounds | first and last date in `kospi_daily.json` |
| t0 | event date and the t = 0 trading date used (equal unless moved) |
| event_window, estimation_window | date ranges for [-20, +20] and [-120, -21] |
| trading_days_present, missing_days | counts and the list of missing days |
| close_t_minus_1, close_t0 | raw closes |
| rebase_rule | `100 * close(t) / close(-1)` |
| alignment_status | `done`, `partial`, `soft anchor` or `rejected` |
| alignment_log | step-by-step log of how t = 0 and each window were resolved |

Status meanings:

- `done`: all 41 event-window closes present.
- `partial`: at least one event-window close is `null` or outside the series bounds, and the t = 0 close is present.
- `soft anchor`: t = 0 moved to the next trading day.
- `rejected`: the t = 0 close is missing.

Precedence when more than one applies: `rejected`, then `partial`, then `soft anchor`, then `done`. The t = 0 move is always recorded in the `t0` field, so it is never hidden by `partial`.

## 8. The five questions, with the defaults applied

| # | Question | Default applied |
|---|---|---|
| 1 | Event window | Coverage [-20, +20]; chart shows [-10, +10] by default |
| 2 | Estimation window | 100 trading days, [-120, -21] |
| 3 | Rebase or second axis | Rebase to 100 at t = -1; raw closes always stored |
| 4 | If KRX fails | Naver as the labelled display source until KRX is confirmed |
| 5 | KOSDAQ | Out of v1 |

## 9. Open items

Still open:

- `validated_events.json` is not in this repository. The nearest file is `registered_events.json`. Say where the record should live, or whether `validated_events.json` is created as part of Chapter 5.
- Chapter 1's coverage rule is quoted from the earlier draft. It is not in this repository, so the 41-day match is not checked here.
- The status precedence in section 7 and the reading of `soft anchor` as "t = 0 moved" are my interpretation. Confirm or correct them.
- The KRX portal check in section 6 needs someone with the portal account.

## 10. What is built

| File | Does |
|---|---|
| `fetch_kospi.py` | Fetches the Naver KOSPI series, parses decimal closes, and writes `kospi_daily.json`. Append-only: a stored row is never rewritten and a mismatch is reported. A same-day row is skipped until 16:00 KST. A parse failure or empty response exits without writing. |
| `kospi_daily.json` | The cached series: 708 rows to 2026-11-27, with source metadata. |
| `align_events.py` | Aligns every event in `registered_events.json` (read-only) and writes `kospi_alignment.json`: the section 7 record plus the rebased line, per event id. |
| `kospi_alignment.json` | Output of the above. Both registered events (2026-09-04 and 2026-09-17) are `done`, 41 of 41 closes. |
| `align_kospi.py` | Aligns an event date: resolves t = 0, both windows, missing days, raw closes at t = -1 and t = 0, the status and the log. Returns the section 7 record and the rebased line. `--self-test` runs the built-in checks. |

Not built yet:

- Writing the record into an event file. The records sit in `kospi_alignment.json` until the open item above is decided; no event file was changed.
- The chart line and card on the pages.
- The nightly job. This repository has no nightly bond-fetch workflow (only register, publish and a weekly self-test), so there was nothing to append to. Run `fetch_kospi.py` then `align_events.py`.
- The calendar cross-check against bond dates (section 3). It needs the bond data, which is not in this repository.
- The KRX access check and the switch to KRX.

Behaviour worth knowing:

- An event whose +20 has not happened yet is `partial` with the missing days listed, never filled in. Re-running the alignment after the series grows moves it to `done`.
- An event dated after the last cached row is `rejected`, because its t = 0 close does not exist yet.
