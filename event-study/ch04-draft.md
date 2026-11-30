# Chapter 4 — KSIC table (draft)

**Status:** draft. My five open questions are decided (section 10). The five recommendations of the "Chapter 4 draft feedback" session are adopted (section 12). Facts to verify before any build are in section 11.

**Provenance:** this file was written without seeing the original Chapter 4 draft, which is not in this repo. The feedback session also saw only a summary of that draft, not the file. Reconcile both with the original before treating this as the source of truth.

## 1. Purpose

Chapter 4 writes the KSIC code **once** for every master issuer, as of the event date, with the revision in force on that date. Chapter 3 reads it and never classifies anything itself.

- It never computes spreads, never selects peers, never touches the index.
- It does not replace the existing `industry_of()` in `build_issuers.py`. That function sorts issuer names into 13 display buckets by substring and is not KSIC. Chapter 4 must not derive a KSIC code from it.

## 2. What exists today

| Piece | What it does | Consequence for Chapter 4 |
|---|---|---|
| `build_issuers.py::industry_of` | name-substring buckets for grouped viewing | not usable as a source. Its non-corporate name sets (`SOVEREIGN_LIKE`, local-government names) can at most propose a `kind` for Chapter 2 or an override to confirm. |
| `fetch_dart.py::get_corp_codes` | issuer name to `corp_code` from `corpCode.xml`, in a dict keyed by name | duplicate names overwrite each other (last wins), so a delisted or duplicate entity can be picked. The partial-match fallback (`hint in cn or cn in hint`) takes the first hit. |
| `fetch_dart.py::ISSUER_HINTS` | 17 manual mappings, 4 non-corporate skips (`None`) | several issuer names map to one `corp_code` (한국주택금융공사 and 한국주택금융공사MBS; 한국전력공사 and 한국전력공사채권). The `None` skips must not turn into `not_applicable` by themselves. |
| master issuers | distinct `issuer` in `issuers.json` `latest_table`, about 394 | generated, not in the repo. Issuer names are bond-name stems (for example `산업금융채권`), not company names. |
| `fetch_dart.py::fetch_metrics` | annual 2024 financials only | the business-report lookup in section 5 needs filing lists with receipt dates, not just 2024 annual figures. |

## 3. Data model

Three layers, so each fact has one writer.

### 3.1 Identity (per master issuer)

| Field | Meaning |
|---|---|
| `issuer` | name as it appears in the master |
| `corp_code` | DART code, or null |
| `stock_code` | issuer's own stock code from `corpCode.xml`, or null (null means unlisted) |
| `kind` | `corporate`, `spc`, `government`, `local_government`, `central_bank`, or null when no issuer type has been confirmed |
| `kind_source` | where the type was confirmed (Chapter 2, or a cited override). It is never a name pattern |
| `match_method` | `exact`, `hint`, `manual`, `partial` |
| `match_status` | `confirmed` or `needs_review` |
| `peer_group` | id of the parent or business group the issuer belongs to (for example one id for 신한은행 and 신한카드), or null when no group is known |
| `peer_group_source` | citation for the group id, or `none` when `peer_group` is null |

`peer_group` here is a **group id** that Chapter 3 uses to exclude same-group siblings. It is not Chapter 3's output record, which is also called `peer_group` and lives in `validated_events.json`. The two live in different files. Null means "no group known", not "verified standalone".

A `partial` match is always `needs_review`. Until confirmed, the issuer's status is `pending` and it is excluded from Chapter 3's universe. Duplicate names are resolved with `stock_code` and `modify_date`, never "last wins".

### 3.2 Revision registry

One row per KSIC revision: `revision`, `notice_date`, `in_force_from`, `in_force_to`, `source`. `revision_in_force(event_date)` returns exactly one revision. The dates are not hard-coded in code. They are loaded from this registry, and the registry values are verified in section 11.

v1 ships two revisions, the 10th and the 11th (section 10). The 9th is not needed: the data starts in April 2024.

### 3.3 Classification (per `corp_code`, per source filing)

| Field | Meaning |
|---|---|
| `event_revision` | revision in force on the event date. The published `code` is expressed in this revision |
| `source_revision` | revision the filing's code was written in |
| `code` | deepest code available (up to 5 digits), in `event_revision` |
| `title` | taken from the official code table of `event_revision`, never typed by hand |
| `division` | first 2 digits, derived here only |
| `group` | first 3 digits, derived here only |
| `derived_via` | `source` (no conversion), `concordance-1to1`, `concordance-n-to-1` or `rename-only` |
| `fiscal_year`, `receipt_date`, `rcept_no` | the filing the code came from |
| `post_event_source` | true when no filing existed before the event and the first later filing was used |
| `retrieved_at` | when it was read |

`division` and `group` are published fields. Chapter 3 never slices code strings.

When the latest filing before the event was filed before the event's revision came into force, `source_revision` differs from `event_revision` and the code needs conversion (section 5). The two fields stay separate so a converted code is never mistaken for a reported one.

## 4. Interface to Chapter 3

Chapter 3 calls `ksic_for(issuer, event_date)` and gets one record:

```json
{
  "issuer": "...", "corp_code": "...", "stock_code": null, "kind": "corporate",
  "peer_group": null,
  "status": "classified | pending | held | unclassified | not_applicable",
  "reason": null,
  "event_revision": "...", "source_revision": "...",
  "code": "...", "title": "...", "division": "..", "group": "..",
  "fiscal_year": 0, "receipt_date": "...", "rcept_no": "...", "post_event_source": false
}
```

| Status | Meaning | Chapter 3 behaviour |
|---|---|---|
| `classified` | code present under the revision in force | use it |
| `pending` | not yet fetched, identity unconfirmed, or issuer type not yet confirmed | main firm: hold `waiting for Chapter 4 KSIC group`. Candidate: excluded and logged. |
| `held` | stopped for an operator decision, with a reason (true misentry, meaning mismatch, split concordance) | main firm: hold `KSIC held: <reason>`. It ends when the operator decides, not by itself. Candidate: excluded and logged. |
| `unclassified` | will not arrive, with a reason (no DART company record, no filing at all) | main firm: hold `KSIC unavailable: <reason>`. This is terminal, not "waiting". Candidate: excluded and logged. |
| `not_applicable` | issuer type confirmed as government, local government or central bank | main firm: hold `non-corporate issuer`, and there is no peer group (the honest default). Candidate: excluded. |

**`not_applicable` is never inferred.** It needs a confirmed `kind` from Chapter 2 or a cited override. A missing `corp_code` or a failed name match is `pending` or `unclassified`, never `not_applicable`, because `fetch_dart.py` matches by name and a match failure would otherwise disappear silently. The row is kept and shown as `not_applicable`; it is not dropped, and no placeholder KSIC code is invented. Special-law corporations that issue bonds and have a `corp_code` take the normal path.

**Reader view.** `pending` and `held` both show as "checking" (for a main firm, Chapter 3's "peer group pending"), never a guessed code. A held candidate is simply not in the peer universe.

**Same-revision guarantee.** For one event date, every record comes from the same `event_revision`. A candidate that cannot be given a code under that revision is `pending`, `held` or `unclassified`. It is never returned under a different revision.

## 5. Sources and precedence

1. **DART business report (사업보고서), the latest one filed before the event date.** The primary source, so the code is as of the event, not as of today. Use the filing's receipt date, not its fiscal year, so a report that did not yet exist is never used for an early-year event. Record fiscal year, receipt date and `rcept_no`. If there is no filing before the event (a new registrant), use the first filing after it and set `post_event_source`. Whether business reports state a KSIC code consistently is the first thing to sample (section 11).
2. **DART `company.json`, field `induty_code`.** A current value as of retrieval, so it cannot give an as-of code for an older event. It is used only as a cross-check, and a difference from the report is logged, not applied. If the sample shows reports do not state a code reliably, the fallback is this field with `as_of: retrieval` on every row. That is a decision for the user, and it is not applied silently.
3. **Overrides file** `ksic_overrides.json`, for issuers with no usable filing or a wrong identity. Every row needs a citation and a date, and is keyed by (`corp_code`, `rcept_no`) so a case is reviewed once. An override that disagrees with the filing is recorded as `override_conflict` and reviewed, not silently applied.
4. **Official revision concordance** from Statistics Korea, used only when `source_revision` differs from `event_revision`:
   - 1:1, N:1 (merge) and rename-only mappings convert automatically and are logged.
   - A split (one old code becoming several) cannot be converted automatically. It is `held`. Chapter 4 never picks one of several.

Not used: `industry_of()`, KRX sector classes (a different scheme), and any guess from the issuer name.

**Mismatches.**

- Different revision, or notation only (spacing, middle dots): resolved by rule, logged, status unaffected.
- True misentry or meaning mismatch (the code is absent from the revision's table, or code and title disagree): `held`.
- Operator decisions are stored per (`corp_code`, `rcept_no`).
- The default is not "take DART and record only the differences". A misentry would pass silently.

**English names.** Not in v1. If added later, use only the English names the Statistics Korea portal publishes for the same revision, and leave a code blank when none exists. Do not translate by hand or mix in English names from DART or other databases, which would break the code and title pair.

**Group id (`peer_group`) sources.** The public business-group designation list, plus a small manual list for financial groups (현대, 신한, 하나, KB, 우리 and similar) kept in the same overrides file with a citation. Which list and how much of the master it covers is verified in section 11. Chapter 4 never infers a group from the issuer name.

## 6. Validation

A build fails if any of these is false:

1. Every master issuer has exactly one status.
2. A `classified` row has `code`, `title`, `event_revision`, `source_revision`, `receipt_date`, `rcept_no` and `retrieved_at`.
3. `code` exists in the official table of `event_revision`, and `title` equals that table's title.
4. `division` and `group` are the prefixes of `code`.
5. No `partial` identity match is `classified`.
6. No two master issuers with the same `corp_code` disagree on code.
7. A non-null `peer_group` has a `peer_group_source` other than `none`, and issuers sharing a `corp_code` share a `peer_group`.
8. `not_applicable` only with a confirmed `kind` and a `kind_source`.
9. `source_revision` differing from `event_revision` means `derived_via` is not `source`.
10. A split concordance is never `classified`.

## 7. Lifecycle

- A new issuer in the master creates a `pending` row at once.
- A row is tied to a filing (`rcept_no`). A new filing creates a new row for later events and does not rewrite the old one, so an old event keeps the code that was in force for it.
- Filing lists are refreshed monthly and whenever a row is `pending`.
- Rows with `needs_review`, `override_conflict` or `held` form a manual review queue, listed in the build log.

## 8. Requirements on Chapter 3 and other code

- **Chapter 3 holds.** Distinguish `pending` (waiting), `held` (waiting for an operator) and the terminal `unclassified` and `not_applicable`. The Chapter 3 draft is amended accordingly.
- **Chapter 3 Step 1.** Dedupe candidates by `corp_code` and exclude any candidate sharing the main firm's `corp_code`. Otherwise 한국주택금융공사MBS appears as a peer of 한국주택금융공사.
- **Chapter 2.** Provide the confirmed issuer type (`kind`) for every master issuer, so `not_applicable` never rests on a name or a missing code.
- **`fetch_dart.py`** is not changed. A new build step (working name `build_ksic.py`) would do the DART calls. Nothing is created in this draft.

## 9. Known limitations

- SPVs usually have no DART company record, so they will be `unclassified`, and an SPV main firm gets no peer group.
- Financial issuers (cards, capital, leasing, public financial institutions) will cluster in a few 3-digit groups. This is a property of KSIC, not of this table.
- If the `company.json` fallback in section 5 is used, a firm's industry is as of retrieval, not as of the event.
- A null `peer_group` means unknown, so sibling exclusion in Chapter 3 is only as complete as the group list.

## 10. Decisions

My five questions:

| Question | Decision |
|---|---|
| Who owns issuer-to-`corp_code` for all master issuers | Chapter 2 owns it and Chapter 4 reads it. If Chapter 2 turns out to carry only the main firm, Chapter 4 builds the mapping (section 3.1) and Chapter 2 reads it from here. There is one writer either way. |
| Which revisions ship in v1 | The 10th and the 11th. The 11th applies from 2024-07-01 (statistics office notice 2024-2, per two secondary sources; the notice itself is not read yet), and data starts 2024-04-08, so events from 2024-04-08 to 2024-06-30 use the 10th. |
| Concordance policy | 1:1, N:1 and rename-only convert automatically. A split is `held`. |
| SPVs | `unclassified` in v1, reason `no DART company record`. An SPV main firm gets no peer group. Revisit after the first build shows how many of the 394 are SPVs. |
| Parent and business group | Add `peer_group` (group id) and `peer_group_source` to the identity table (section 3.1). Chapter 3 Step 1 excludes candidates whose `peer_group` equals the main firm's. A null id never matches. |

## 11. Verify before building

Secondary sources only so far. Nothing below has been read from a primary source.

1. **11th revision dates.** Two secondary sources give notice 2024-2 in January 2024 and application from 2024-07-01: a [municipal guide](https://www.suwon.go.kr/sw-www/deptHome/dep_eco/eco02/eco08_02/eco08_04_02.jsp) and an [Asia Economy article](https://www.asiae.co.kr/en/article/2023122811014735800). A third source used 2024-01-01 as a survey baseline, which is not the effective date unless the notice says so. Read the notice itself.
2. **10th revision end date and start.** Take them from the same primary source. They are not used in code until read there.
3. **Do business reports state a KSIC code consistently?** Sample about 10 issuers, including some whose code changed between the 10th and 11th revisions, and compare against the portal. This decides whether section 5 source 1 is feasible. Also check what DART `company.json` `induty_code` means (which revision, 3 or 5 digits), as the cross-check.
4. **Official code tables and concordance** for the 10th and 11th revisions, from the Statistics Korea classification portal.
5. **Group list.** Which public business-group designation list to use, and how many of the master issuers it covers. The remainder goes in the manual list.

**First dry run, in this order** (the counts make the policies concrete):

1. Issuers whose code changed from the 10th to the 11th revision, by mapping type (1:1, split, merge, rename-only). The number of splits matters most, because every split is `held`.
2. Issuers where the filing's code and the portal disagree.
3. Issuers with no `corp_code`.
4. Issuers whose first filing is later than the earliest event.

Also count issuers per status and per 3-digit group. That count is the open dry run in Chapter 3 (median group size).

**Blocked in this session:** no `DART_API_KEY` is set, and `issuers.json` is not in the repo, so item 3 and the counts cannot run here.

## 12. Adopted from the "Chapter 4 draft feedback" session

That session answered five questions from the original draft. All five recommendations are adopted.

| # | Question | Adopted | Changed here |
|---|---|---|---|
| 1 | Non-corporate issuers | Show them as `not_applicable`, never drop the row, no placeholder code. Never infer from a missing `corp_code`. Default to "no peers". | Status renamed from `non_corporate`. `kind` now comes from Chapter 2, not name patterns. |
| 2 | Report basis | Latest report already filed before the event. Record fiscal year, receipt date and `rcept_no`. First later filing flagged `post_event_source`. Separate `source_revision` and `event_revision`. | Primary source moved from `company.json` to the filed business report. `retrieved_at`-based limitation removed. |
| 3 | Mismatches | Keep `held`, but narrow it. Resolve revision and notation differences by rule. Store operator decisions per (`corp_code`, `rcept_no`). Define the reader view. | New `held` status and the mismatch rules in section 5. |
| 4 | English names | Leave out of v1. If added, portal names of the same revision only. | Stated in section 5. |
| 5 | 10th to 11th full check | Run first. Splits cannot convert automatically and are `held`. | First dry run in section 11. Split rule in section 5. |

Two checks that session raised without being asked: events before the 10th revision would need the 9th (not the case, data starts 2024-04), and `company.json` is a current value that cannot serve as-of (handled in section 5).
