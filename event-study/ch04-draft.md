# Chapter 4 — KSIC table (first draft)

**Status:** first draft with the five open questions decided (section 10). Four facts must still be verified before any build (section 11).

## 1. Purpose

Chapter 4 writes the KSIC code **once** for every master issuer, with the revision in force on the event date. Chapter 3 reads it and never classifies anything itself.

- It never computes spreads, never selects peers, never touches the index.
- It does not replace the existing `industry_of()` in `build_issuers.py`. That function sorts issuer names into 13 display buckets by substring and is not KSIC. Chapter 4 must not derive a KSIC code from it.

## 2. What exists today

| Piece | What it does | Consequence for Chapter 4 |
|---|---|---|
| `build_issuers.py::industry_of` | name-substring buckets for grouped viewing | not usable as a source. Its non-corporate sets (`SOVEREIGN_LIKE`, local-government names) can only seed `kind`. |
| `fetch_dart.py::get_corp_codes` | issuer name to `corp_code` from `corpCode.xml`, in a dict keyed by name | duplicate names overwrite each other (last wins), so a delisted or duplicate entity can be picked. The partial-match fallback (`hint in cn or cn in hint`) takes the first hit. |
| `fetch_dart.py::ISSUER_HINTS` | 17 manual mappings, 4 non-corporate skips | several issuer names map to one `corp_code` (한국주택금융공사 and 한국주택금융공사MBS; 한국전력공사 and 한국전력공사채권). |
| master issuers | distinct `issuer` in `issuers.json` `latest_table`, about 394 | generated, not in the repo. Issuer names are bond-name stems (for example `산업금융채권`), not company names. |

## 3. Data model

Three layers, so each fact has one writer.

### 3.1 Identity (per master issuer)

| Field | Meaning |
|---|---|
| `issuer` | name as it appears in the master |
| `corp_code` | DART code, or null |
| `stock_code` | issuer's own stock code from `corpCode.xml`, or null (null means unlisted) |
| `kind` | `corporate`, `non_corporate` (government, central bank, local government), or `spc` |
| `match_method` | `exact`, `hint`, `manual`, `partial` |
| `match_status` | `confirmed` or `needs_review` |
| `peer_group` | id of the parent or business group the issuer belongs to (for example one id for 신한은행 and 신한카드), or null when no group is known |
| `peer_group_source` | citation for the group id, or `none` when `peer_group` is null |

`peer_group` here is a **group id** that Chapter 3 uses to exclude same-group siblings. It is not Chapter 3's output record, which is also called `peer_group` and lives in `validated_events.json`. The two live in different files. Null means "no group known", not "verified standalone".

A `partial` match is always `needs_review`. Until confirmed, the issuer's status is `pending` and it is excluded from Chapter 3's universe. Duplicate names are resolved with `stock_code` and `modify_date`, never "last wins".

### 3.2 Revision registry

One row per KSIC revision: `revision`, `notice_date`, `in_force_from`, `in_force_to`, `source`. `revision_in_force(event_date)` returns exactly one revision. The dates are not hard-coded in code. They are loaded from this registry, and the registry values are verified in section 11.

### 3.3 Classification (per `corp_code` and revision)

| Field | Meaning |
|---|---|
| `revision` | revision the code is expressed in |
| `code` | deepest code available (up to 5 digits) |
| `title` | taken from the official code table of that revision, never typed by hand |
| `division` | first 2 digits, derived here only |
| `group` | first 3 digits, derived here only |
| `derived_via` | `source` (as reported) or `concordance-1to1` |
| `source`, `source_revision`, `retrieved_at` | where, under which revision, and when |

`division` and `group` are published fields. Chapter 3 never slices code strings.

## 4. Interface to Chapter 3

Chapter 3 calls `ksic_for(issuer, event_date)` and gets one record:

```json
{
  "issuer": "...", "corp_code": "...", "stock_code": null, "kind": "corporate",
  "peer_group": null,
  "status": "classified | pending | unclassified | non_corporate",
  "reason": null,
  "revision": "...", "code": "...", "title": "...", "division": "..", "group": "..."
}
```

| Status | Meaning | Chapter 3 behaviour |
|---|---|---|
| `classified` | code present under the revision in force | use it |
| `pending` | not yet fetched, identity unconfirmed, or ambiguous concordance | main firm: hold `waiting for Chapter 4 KSIC group`. Candidate: excluded and logged. |
| `unclassified` | will not arrive, with a reason (no DART company record, code not in the revision's table) | main firm: hold `KSIC unavailable: <reason>`. This is terminal, not "waiting". Candidate: excluded and logged. |
| `non_corporate` | government, central bank, local government | main firm: hold `non-corporate issuer`. Candidate: excluded. |

**Same-revision guarantee.** For one event date, every record comes from the same revision. A candidate with no code under that revision is `pending` or `unclassified`. It is never returned under a different revision.

## 5. Sources and precedence

1. **DART `company.json`, field `induty_code`, by `corp_code`.** Primary source. Which revision it uses and how many digits it carries are not known (section 11).
2. **Overrides file** `ksic_overrides.json`, for issuers with no DART company record or a wrong identity. Every row needs a citation and a date. An override that disagrees with DART is recorded as `override_conflict` and reviewed, not silently applied.
3. **Official revision concordance** from Statistics Korea, used only when the DART code is in a different revision than the one required. Convert only when the mapping at the 3-digit level is 1:1 or N:1. A 1:N mapping becomes `pending` with reason `ambiguous concordance`. Chapter 4 never picks one of several.

Not used: `industry_of()`, KRX sector classes (a different scheme), and any guess from the issuer name.

**Group id (`peer_group`) sources.** The public business-group designation list, plus a small manual list for financial groups (현대, 신한, 하나, KB, 우리 and similar) kept in the same overrides file with a citation. Which list and how much of the master it covers is verified in section 11. Chapter 4 never infers a group from the issuer name.

## 6. Validation

A build fails if any of these is false:

1. Every master issuer has exactly one status.
2. A `classified` row has `code`, `title`, `revision`, `source` and `retrieved_at`.
3. `code` exists in the official table of its stated revision, and `title` equals that table's title.
4. `division` and `group` are the prefixes of `code`.
5. No `partial` identity match is `classified`.
6. No two master issuers with the same `corp_code` disagree on code.
7. A non-null `peer_group` has a `peer_group_source` other than `none`, and issuers sharing a `corp_code` share a `peer_group`.

## 7. Lifecycle

- A new issuer in the master creates a `pending` row at once.
- Codes are refreshed monthly and whenever a row is `pending`. Industry codes change rarely, and 394 `company.json` calls are cheap.
- v1 does not time-travel a firm's own industry: the code is as of `retrieved_at`, even for older events. This is a known limitation (section 9).
- Rows with `needs_review`, `override_conflict` or `ambiguous concordance` form a manual review queue, listed in the build log.

## 8. Requirements on Chapter 3 and other code

- **Chapter 3 hold wording.** Distinguish `pending` (waiting) from `unclassified` and `non_corporate` (terminal). The Chapter 3 draft is amended accordingly.
- **Chapter 3 Step 1.** Dedupe candidates by `corp_code` and exclude any candidate sharing the main firm's `corp_code`. Otherwise 한국주택금융공사MBS appears as a peer of 한국주택금융공사.
- **`fetch_dart.py`** is not changed. A new build step (working name `build_ksic.py`) would do the DART calls. Nothing is created in this draft.

## 9. Known limitations

- SPVs usually have no DART company record, so they will be `unclassified`, and an SPV main firm gets no peer group.
- Financial issuers (cards, capital, leasing, public financial institutions) will cluster in a few 3-digit groups. This is a property of KSIC, not of this table.
- A firm's own industry changes are not tracked.
- A null `peer_group` means unknown, so sibling exclusion in Chapter 3 is only as complete as the group list.

## 10. Decisions

| Question | Decision |
|---|---|
| Who owns issuer-to-`corp_code` for all master issuers | Chapter 2 owns it and Chapter 4 reads it. If Chapter 2 turns out to carry only the main firm, Chapter 4 builds the mapping (section 3.1) and Chapter 2 reads it from here. There is one writer either way. |
| Which revisions ship in v1 | Exactly the revisions whose in-force interval overlaps the data window (data starts 2024-04-08). If the 11th revision is in force by that date, ship the 11th only. Otherwise ship the 10th and the 11th. Settled by verification item 1 in section 11. |
| Concordance policy | Convert only when the 3-digit mapping is 1:1 or N:1. A 1:N mapping is `pending` with reason `ambiguous concordance`. |
| SPVs | `unclassified` in v1, reason `no DART company record`. An SPV main firm gets no peer group. Revisit after the first build shows how many of the 394 are SPVs. |
| Parent and business group | Add `peer_group` (group id) and `peer_group_source` to the identity table (section 3.1). Chapter 3 Step 1 excludes candidates whose `peer_group` equals the main firm's. A null id never matches. |

## 11. Verify before building

These came from a web search and could not be confirmed from primary sources in this session.

1. **11th revision dates.** It was notified in January 2024 (one source gives notice 2024-2). Sources disagree on when it applies: 2024-07-01 for manufacturing in one municipal document, 2024-01-01 as the survey baseline in another. Read the notice itself.
2. **10th revision effective date.** Take it from the same primary source. It is not used in code until read there.
3. **What `induty_code` means in DART.** Which revision, and 3-digit or 5-digit. Call `company.json` for about 10 issuers, including some whose code changed between the 10th and 11th revisions, and compare against the official tables.
4. **Official code tables and concordance** for each shipped revision, from the Statistics Korea classification portal.
5. **Group list.** Which public business-group designation list to use, and how many of the master issuers it covers. The remainder goes in the manual list.

Also, after identity resolution, count issuers per status and per 3-digit group. That count is the open dry run in Chapter 3 (median group size).

**Blocked in this session:** no `DART_API_KEY` is set, and `issuers.json` is not in the repo, so items 3 and the counts cannot run here.
