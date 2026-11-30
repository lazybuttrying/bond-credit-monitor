# Chapter 3 — Peer group selection (revised draft)

**Status:** revised draft. The review decisions of the Nov 26 feedback round are applied (section 10).
Parameters marked **[set from data]** are still open and must be fixed from a dry run before Chapter 3 is frozen.

**Provenance:** this file was rebuilt from the Nov 26 draft message because the original `event-study/ch03-draft.md` was not present in this checkout. Reconcile it with the original before treating either as the source of truth.

## 1. Purpose

Chapter 3 picks exactly 5 peers for the main firm, each with a written reason.

- It never computes spreads, never classifies industry, never touches the index.
- Its only output is one `peer_group` record, which Chapter 10 puts into the single event view.

## 2. Inputs and handoff

| From | What | Used for |
|---|---|---|
| Chapter 2 | main-firm record: event date, `corp_code` | event date, window, identity |
| Chapter 4 | issuer-to-KSIC table for **all master issuers**: code, title, KSIC revision in force on the event date | Step 1 universe, main-firm group |

Rules:

- Chapter 3 never classifies a firm. The KSIC code is written once by Chapter 4 and read here, for the main firm and for every candidate, from the same table and the same revision.
- Chapter 3 reads the table through `ksic_for(issuer, event_date)` (see `ch04-draft.md`) and never slices code strings. It uses the returned `group` and `division`.
- Main firm, by Chapter 4 status:
  - `pending`: hold with reason `waiting for Chapter 4 KSIC group`.
  - `held`: hold with reason `KSIC held: <reason>`. Chapter 4 has stopped for an operator decision, so it ends when the operator decides, not by itself.
  - `unclassified`: hold with reason `KSIC unavailable: <reason>`. This is terminal, not "waiting".
  - `not_applicable`: hold with reason `non-corporate issuer`, and the record has no peer group. This is Chapter 4's renamed `non_corporate` status. It is set only when the issuer type is confirmed, never from a missing code.
- Chapter 3 does not guess and does not read KSIC from DART itself.
- A candidate that is not `classified` is excluded and logged with its Chapter 4 status and reason. It is never guessed.
- Master issuers can share a `corp_code` (for example 한국주택금융공사 and 한국주택금융공사MBS). Step 1 dedupes candidates by `corp_code` and excludes any candidate with the main firm's `corp_code`.
- A held record must render on the page as "peer group pending", not as an empty section.

## 3. Method and variants

Industry plus size plus book-to-market plus P/B. Book-to-market and P/B are the same ratio inverted, so both are recorded per peer. Only B/M is used for ranking.

| Variant | When | Size measure | Ranking measure | Recorded |
|---|---|---|---|---|
| `v1-listed` | main firm's own `corp_code` has a stock code | market cap | log distance of book-to-market | market cap, B/M, P/B |
| `v1-unlisted` | main firm has no stock code of its own | total assets | log distance of total assets | total assets only, no B/M, no P/B |

- "Listed" means the issuer itself has a stock code. A parent's ticker does not count. The bank subsidiaries mapped to holding-company tickers in `build_divergence.py` are unlisted for this chapter. Do not reuse that mapping.
- In `v1-unlisted`, total assets is used for the main firm and every candidate, listed or not. Market cap is never mixed with total assets.
- The page states the variant. For `v1-unlisted` it says "matched on industry and size only".

## 4. Data timing

- **Trading-day calendar and t=0 (Chapter 5, `ch05-draft.md` sections 3 and 4):** Chapter 5 defines the calendar and t=0 once. If the event date is not a trading day, t=0 is the next trading day. Chapter 3 counts its plus or minus 20 trading days from that t=0 and finds the measurement date on that same calendar. Chapter 3 does not keep its own calendar.
- **Measurement date:** the last trading day of the month before the event month, so the event cannot contaminate the match.
- **Market cap:** KRX close at the measurement date.
- **Book equity and total assets:** the latest DART report (annual, half-year or quarterly) whose **receipt date is on or before the measurement date**. Filing date decides, not period end. Record the fiscal period end, the receipt date and the retrieval date.
- **Statement basis:** use the main firm's basis (consolidated if it files one, otherwise separate). A candidate whose available basis differs is still ranked but is flagged in its source line.
- **Unusable equity:** book equity at or below zero makes log B/M undefined. Such a candidate is rejected at Step 2 with reason `book equity <= 0`. If the main firm has it, the chapter holds with that reason.
- **Missing financials:** if the main firm has no usable total assets (for example an SPV that files no DART report), the chapter holds with reason `no total assets available`. A candidate without them is rejected and logged.

## 5. Selection: six steps

Every step is logged `done`, `rejected` or `held`, with a reason.

**Step 1 — Universe.** All master issuers in the same KSIC group (3-digit level, Chapter 4 table), excluding:

- the main firm itself;
- non-corporate issuers (Chapter 4 status `not_applicable`);
- issuers whose Chapter 4 `peer_group` id equals the main firm's, meaning the same parent or business group (a shock to the parent would contaminate the peer). A null id never matches. This id is not the `peer_group` output record defined in section 9;
- issuers with no Chapter 4 code.

**Step 2 — Size band.** Keep candidates whose size is between 70% and 130% of the main firm's at the measurement date (market cap in `v1-listed`, total assets in `v1-unlisted`). Candidates with unusable equity or missing financials are rejected here.

**Step 3 — Rank.** Produce the full ranked list of survivors, closest first. Ranking is by absolute log distance, so half and double count the same:

- `v1-listed`: `|ln(BM_peer / BM_main)|`
- `v1-unlisted`: `|ln(TA_peer / TA_main)|`

Ties are broken by size distance, then by `corp_code`, so nightly rebuilds are reproducible.

**Step 4 — Walk and exclude.** Walk the ranked list in order and accept the first 5 that pass both checks (section 6). Every dropped candidate goes into the `dropped` list with its rank and reason, and the next-ranked candidate is promoted.

**Step 5 — Reasons.** Write each peer's reason from the template (section 8), generated from the recorded numbers so the sentence and the numbers cannot disagree.

**Step 6 — Write.** Write the `peer_group` record into `validated_events.json` next to the main-firm record. The write is atomic (temp file, then rename).

## 6. Exclusion checks (Step 4)

The event window is the event date plus or minus 20 trading days.

1. **Material event.** Drop a peer that had either of these inside the window:
   - a validated event where the peer is the main firm;
   - a rating change for the peer, dated at the **first-observed** date (not the 2-trading-day confirmation date).

   Issuance announcements do not count: issuers issue routinely, so counting them would exclude almost everyone.
2. **Trade coverage.** Drop a peer with too few usable trading days on either side of the event date. "Usable" means issuer-days that survive the pipeline's noise filter (3 or more trades). Minimum usable issuer-days per side: **[set from data]**, start at 5. A peer that would draw only a dot, or no line, is dropped, not kept with a flag.

## 7. Widening and shortfall

If the strict pass (3-digit group, band 70–130%) yields fewer than 5 peers, widen in this order, one tier at a time, and stop as soon as there are 5:

| Tier | Group | Band |
|---|---|---|
| 1 (strict) | 3-digit | 70–130% |
| 2 | 3-digit | 50–200% |
| 3 | division (2-digit) | 50–200% |

- Candidates from an earlier tier always rank ahead of candidates from a later tier.
- Every peer carries its `tier`. The reason sentence states any widening, for example "same division, different 3-digit group".
- If tier 3 still gives fewer than 5, the record ships short with status `shortfall`. A bad match is never used to fill the list.
- **[set from data]** Before freezing: count master issuers per KSIC 3-digit group. If the median group has fewer than 6, strict-tier shortfalls will be the normal case and the tier table above is not optional.

## 8. Reason template

Six items per peer. No peer ships without all six.

1. Peer name.
2. KSIC code and title.
3. Size and its ratio to the main firm: market cap in `v1-listed`, total assets in `v1-unlisted`.
4. Book-to-market and P/B in `v1-listed`. In `v1-unlisted` this item reads "not used (v1-unlisted)".
5. One sentence on why the peer is comparable, generated from the recorded numbers and the tier.
6. Source and date of the numbers: KRX close at the measurement date for market cap; DART report with fiscal period end, receipt date and retrieval date for book equity or total assets; statement basis, flagged if it differs from the main firm's.

## 9. Record

```json
{
  "peer_group": {
    "status": "ok | shortfall | held",
    "hold_reason": null,
    "method_variant": "v1-listed | v1-unlisted",
    "measurement_date": "YYYY-MM-DD",
    "inputs": {
      "main_corp_code": "...",
      "event_date": "YYYY-MM-DD",
      "ksic": { "code": "...", "title": "...", "revision": "..." }
    },
    "peers": [
      {
        "rank": 1,
        "tier": 1,
        "corp_code": "...",
        "name": "...",
        "ksic": { "code": "...", "title": "..." },
        "size": { "measure": "market_cap | total_assets", "value": 0, "ratio_to_main": 0.0 },
        "book_to_market": null,
        "price_to_book": null,
        "source": { "size": "...", "book": "...", "basis": "consolidated | separate" },
        "reason": "..."
      }
    ],
    "dropped": [
      { "rank": 0, "corp_code": "...", "reason": "..." }
    ],
    "step_log": [
      { "step": 1, "result": "done | rejected | held", "reason": "..." }
    ]
  }
}
```

## 10. Decisions log (Nov 26 review)

| Question | Decision |
|---|---|
| Unlisted main firm | **Option A**, total-assets fallback, `method_variant: "v1-unlisted"`. Only about 19 of 394 issuers are directly listed, so Option B would leave most events with no peer section. |
| Widening | Keep, as explicit tiers (section 7). Each peer carries its tier. Shortfall stays a shortfall if tier 3 fails. |
| Zero-trade peer | Drop, defined on usable issuer-days after the noise filter, on both sides of the event. |
| Material event definition | Validated events plus rating changes within plus or minus 20 trading days. Issuance announcements do not count. Rating-change date is first-observed. |
| Chapter 3 / 4 handoff | Chapter 3 waits for Chapter 4. Chapter 4 publishes the code for all master issuers under one revision. Chapter 3 never reads KSIC from DART. |
| Book equity timing | Latest report, quarterly included, with receipt date on or before the measurement date. |
| Added in review | Same-parent siblings excluded; non-positive book equity rejected; explicit Step 3 full ranking with deterministic tie-break; atomic write of the record. |

## 11. Requirements this places on other chapters and code

- **Chapter 4:** publish the issuer-to-KSIC table for all master issuers, one revision, not only the main firm. It also carries `stock_code` and the `peer_group` group id used by Step 1.
- **`fetch_dart.py`:** it currently pulls only the 2024 annual report. It needs quarterly and half-year report codes, receipt dates, and total assets (the same account table it already reads for equity).
- **Chapter 5 (`ch05-draft.md` section 3):** the calendar is `kospi_calendar.json`, one `{date, is_trading_day}` row for every calendar date from the first to the last series date. Dates after the last row are not listed, so an event or measurement date past the end cannot be placed yet. `bond_data_present` is not in the calendar, because it needs the bond dates, which are not in this repo. Until then Chapter 3's trade-coverage check tells a holiday from a bond-data gap by taking the trading days from this calendar and the bond-side days from the event's own `dates` list or, when available, the bond data.
- **`validated_events.json` (proposed):** Chapter 2 owns the file, each chapter writes only its own keyed section, writes are atomic. The file is not in the repo yet.
- **Chapter 10:** render `held` as "peer group pending", `shortfall` with the actual count, and `v1-unlisted` with its "industry and size only" note.
