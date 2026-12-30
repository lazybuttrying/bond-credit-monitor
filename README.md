# Corporate Bond Credit Spread Monitor

A local-first data engineering project that ingests Korean over-the-counter
bond trade data (KOFIA), computes issuer-level credit spreads, and serves a
static monitoring dashboard with automated anomaly alerts.

The project implements a complete data engineering workflow using Python,
pandas, PyArrow, cron, and GitHub Pages. It covers incremental and idempotent
ingestion, workflow orchestration, data quality, analytical modeling,
automated verification, and observability.

The current V1 runs on a single VM with a nightly cron and serves a static
site. Airflow orchestration is designed and verified in a local trial but not
yet the production scheduler. A cloud warehouse (PostgreSQL + dbt) migration
is intentionally left as a future enhancement.

Live dashboard: https://sdykim.me/bond-credit-monitor/

## Project context

This is a self-directed data engineering project built to apply
production-oriented practices to public financial data.

Data coverage: 2024-04 through 2026-10, 589 Parquet files. Dashboard data
is current through 2026-10-20 (collector recovery pending, see Current
status).

## Architecture

```mermaid
flowchart TD
    A["KOFIA file server"] --> B["download.sh (sequential fetch)"]
    B --> C["Parquet raw layer"]
    C --> D["process_file: tenor buckets, KTB baseline, amount weighting"]
    D --> E["Staging: issuer-day spread rows"]
    E --> F["Analytics: issuers.json, structure, divergence, events"]
    F --> G["GitHub Pages static dashboard"]
    H["Nightly cron 22:40 KST"] --> B
    H --> D
    H --> F
    F --> I["Anomaly alerts (z-score + 5d change)"]
    B --> J["Audit: download.log, md5 dedup, ratings state"]
```

## Main features

- Incremental ingestion of one new daily file per trading day.
- Idempotent downloads: flock, `.part` files with rename on completion,
  md5 deduplication, circuit breaker on repeated failures.
- Sequential fetching with 3-second gaps (server politeness: the file
  server drops connections mid-transfer and does not support Range).
- Issuer-day spreads: 9 tenor buckets, same-bucket KTB median baseline,
  amount-weighted, 5-trading-day rolling median smoothing.
- Noise filter: issuer-days with fewer than 3 trades are dropped.
- Rule-based 13-industry issuer classification with substring-trap
  handling (ordering rules, not just keyword matching).
- Rating-change tracking per bond, confirmed after 2 trading days,
  merged into issuer-level events.
- Anomaly alerts: 90-day z-score above 2.0 and 5-day move of at least
  10bp, with a 7-day cooldown per issuer.
- Nightly cron: fetch, aggregate, track ratings, build, alert.
- Static-site serving on GitHub Pages (near-zero operating cost).
- Verification harnesses for every generated page (syntax check,
  placeholder sweep, headless render check).

## Data sources

| Source | File pattern | Grain | Frequency |
|---|---:|---|---:|
| KOFIA bond trades | `result_today_*.xlsx.parquet` | One row per trade, ~5,900 rows/day | Daily |
| KOFIA bond issues | `kofia_bis_bond_issue_*.csv.parquet` | One row per issue, ~75,600 rows/day | Daily |
| DART financial statements | `dart_financials.json` | Debt ratio, interest coverage per issuer | Annual (2024) |
| Naver stock closes | Per-ticker cache via fchart | Daily closes for 23 listed mappings | On build |
| ECOS market rates | `backtest/ecos_daily.csv` | KTB 3y, corp AA- 3y, BBB- 3y | Reference only, not an input |

Notes: missing files on the source server return HTTP 500, not 404, so
absence is detected by status code, not by listing. ECOS data is used only
for validation, never as a dashboard input.

## Technology stack

- Python (pandas, PyArrow)
- Parquet (Snappy)
- cron (production scheduler)
- Apache Airflow 2.10.5 (DAG designed and verified in a local trial)
- GitHub Pages (static serving)
- Node (generated-page verification harnesses)
- Git

## Project structure

```text
.
├── download.sh               # Idempotent nightly fetch
├── build_issuers.py          # Core transform: issuer-day spreads (shared)
├── build_html.py             # Main dashboard page
├── build_trends.py           # Industry trend page
├── build_structure.py        # Maturity wall + within-rating dispersion
├── build_divergence.py       # Bond-stock divergence page
├── build_events.py           # Event-based market-reaction page
├── build_monthly.py          # Retired monthly page (superseded by events)
├── track_ratings.py          # Per-bond rating-change tracking
├── check_alerts.py           # Anomaly alerts with cooldown
├── build_bonds.py            # Corporate-group contagion helper
├── fetch_dart.py             # DART financials fetch
├── r2_store.py               # Trade data store on Cloudflare R2: move, pull, save
├── fetch_trades.py           # New files from the file server into the bucket
├── nightly_build.py          # All builders on a fresh clone, and the pre-deploy check
├── pages_deploy.py           # Cloudflare Pages deploy (site + request worker)
├── github_pages/             # Built site (main + sub-pages)
│   ├── curves/               # Definitions: KTB curve, traded market median,
│   │                         #   quoted spread, market curve (hand-written)
│   └── curve-method/         # Formulas behind the KTB, market, bank and corporate curves
├── backtest/                 # ECOS validation, backtests, benchmarks
└── DASHBOARD_SPEC.md         # Dashboard specification
```

## Prerequisites

- Python with pandas and PyArrow (this workspace uses
  `~/workspace/airflow-bond/trial/.venv/bin/python`)
- Node (for generated-page verification)
- Network access to the KOFIA file server for fetching

## Environment configuration

No secrets are required for the core pipeline: all inputs are public
market data. The DART fetch uses an API key supplied by the operator and
is never committed to the repository.

### Deploying the site and the request worker

`pages_deploy.py` uploads the static site and `request-api/_worker.js` to the
Cloudflare Pages project. It needs only a Cloudflare API token, with no agent
platform or machine-specific path:

```bash
pip install blake3
python3 pages_deploy.py --from-repo --dry-run   # list what would be sent, no network
export CLOUDFLARE_API_TOKEN=...                 # "Cloudflare Pages: Edit" on the account
export CLOUDFLARE_ACCOUNT_ID=...
python3 pages_deploy.py --from-repo             # deploy
```

Run it on the machine that builds the pages, after a build. A deployment
replaces the whole site, and a fresh clone lacks data files that are built but
not committed (`market_data.js`, `intraday-data/` and others). The script stops
when a file that a page loads is missing.

`--from-repo` takes `github_pages/` as the site root and the worker from
`request-api/_worker.js`. That layout is an assumption: the earlier bundle was
built outside this repository, so compare the `--dry-run` listing with the live
site before the first deploy. A deployment without the worker would remove the
`/api` routes, so the script refuses to deploy one. `CF_PAGES_PROJECT` overrides
the project name (default `bond-credit-monitor`). The `publish-registered`
workflow is separate: it copies the built page to the GitHub Pages serving
repository.

How submitted event requests are checked and, once approved, registered, and
the worker's secrets and admin endpoints, are described in
`request-api/README.md`.

## Running the pipeline

Nightly (production, cron `bond-dashboard-refresh`, 22:40 KST):

```text
download -> build_issuers -> track_ratings -> build_html
  -> build_structure -> build_divergence -> check_alerts
```

Manual run of the core transform and a page build:

```sh
python build_issuers.py
python build_events.py
python build_html.py --github
```

The events builder caches its daily series in
`github_pages/monthly/daily_series_v3.json`. To rebuild only the event
cards after a text edit, without the Parquet files:

```sh
python build_events.py --from-cache
python test_build_events.py
```

Article text and links on the events page come from outside, also through its
link analysis. `node --test test_events_page.mjs` checks that they stay plain
text in `github_pages/monthly/template.html` and `github_pages/index.html`.

Spread figures in the card texts are placeholders filled from the series,
and each card's `expect` states what its sentence claims. When the data no
longer supports a claim, a full build keeps that card as last published and
prints a warning. `--from-cache` and the tests stop instead, so rewrite the
sentence and its `expect` there.

In the committed cache, the 11 days from 2026-11-12 to 2026-11-26 were
taken from the live site's published payloads and have no REIT,
construction or real-estate values. A full build with the Parquet files
recomputes them.

## Data store on R2

The trade data moves from one machine's disk to a private Cloudflare R2 bucket.
The workflow `nightly-data.yml` then needs no machine that is always on. It
fetches new files into the bucket, builds every page from a fresh clone, checks
the result against the live site and deploys it.

| Prefix | Contents | Rule |
|---|---|---|
| `raw/trades/`, `raw/issues/` | one Parquet file per day, as fetched | written once, never replaced |
| `raw/reference/` | `dart_financials.json`, `backtest/` | written once |
| `state/` | rating history, alert cooldowns, md5 record, FreeSIS tables | replaced by each build |
| `state-history/` | daily copies of `state/` | kept for 30 days |
| `build/` | the last deployed site and the computed JSON | can be rebuilt |

R2 has no object versioning. The scripts never overwrite `raw/`, and a bucket
lock rule on that prefix blocks deleting and overwriting for everyone else too.

What can be downloaded again and what cannot:

| Data | Source | If the local copy is lost |
|---|---|---|
| FreeSIS tables | public API, history back to 2010 | download again |
| Stock closes, DART financials | public APIs | download again |
| Rating history, computed JSON, pages | computed from the trade files | compute again |
| Trade and issue files that the file server lists | file server | download again while the server runs |
| Trade and issue files that it does not list | only the machine that has them | lost |
| `backtest/`, alert cooldowns, `download.log` | only the machine that has them | lost, no page needs them |

### Setup

1. In Cloudflare, create the private bucket `bond-credit-monitor-data`. Do not
   reuse the bucket of the request worker. Under Settings, add a bucket lock
   rule for the prefix `raw/` with indefinite retention. A rule without that
   prefix locks `state/` and `build/` too, and the run then stops.
2. Create an R2 API token with "Object Read & Write" for this bucket only, and
   an API token with "Cloudflare Pages: Edit".
3. In GitHub (Settings, Secrets and variables, Actions) add the secrets
   `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `CLOUDFLARE_ACCOUNT_ID` and
   `CLOUDFLARE_API_TOKEN`. The variable `R2_BUCKET` is needed only for another
   bucket name.
4. Run the workflow "Nightly data build" by hand, one mode after the other:
   `report` compares the file server, the bucket and the live site and changes
   nothing. `fetch` fills the bucket and carries on where it stopped when it is
   run again. `build` also builds and checks the pages. `preview` also puts them on a
   separate Cloudflare address, without the request API. `deploy` also deploys.
5. Set the repository variable `NIGHTLY_BUILD_ENABLED` to `true`. Until then
   the 22:40 KST schedule does nothing.

If `report` names days that only the live site has, a build would delete them,
and the check stops it. Those files have to come from the machine that built the
site: `python3 r2_store.py upload ~/workspace/bond-data --dry-run`, then without
`--dry-run`.

The check stops a deployment that lacks trading days or more than 10% of the
issuers of the live site. When stock prices or FreeSIS cannot be reached, the
page concerned keeps its live version. The insurance page is a finished
analysis of the data to 2026-11-03 and is not rebuilt. GitHub disables schedules in a public
repository after 60 days without activity.

## Services

| Service | Responsibility |
|---|---|
| `bond-data-evening-fetch` (cron, 22:00 KST) | Fetch new daily files |
| `bond-dashboard-refresh` (cron, 22:40 KST) | Aggregate, track ratings, build, alert |
| `nightly-data.yml` (GitHub Actions, 22:40 KST) | Replaces the two above once `NIGHTLY_BUILD_ENABLED` is set |
| GitHub Pages | Static dashboard serving |
| Airflow trial (local, port 8080) | `bond_monitor_daily` DAG: design and verification only |

## Data layers

| Layer | Contents | Format |
|---|---|---|
| `raw` | Source data with minimal transformation: KOFIA trade and issue files, DART financials, stock close caches | Parquet, JSON |
| `staging` | Typed, cleaned, standardized intermediates from `process_file`: issuer-day rows (date, issuer, rating, spread, trade count, amount) and tenor rows, after the 3-trade filter and 5-day rolling median | DataFrame (in-memory; persisted via `issuers.json` series) |
| `analytics` | Business-ready outputs: `issuers.json` (spreads, z-scores, latest table), `structure_data.js`, `divergence_data.js`, events payload (inlined into the page) | JSON, JS |
| `audit` | Operational history: `download.log`, `converted_md5.txt`, `.ratings_state.json`, alert cooldown state, ECOS validation files | Log, JSON, CSV |

Layers are file-based, not warehouse schemas: the same raw, staging,
analytics, audit separation as a warehouse project, without a database
server. This is a deliberate cost and simplicity tradeoff for a
single-operator pipeline.

## Execution audit

Each nightly run leaves:

- `download.log`: fetch attempts, failures, and circuit-breaker trips.
- `converted_md5.txt`: md5 of every converted file (the dedup record).
- `.ratings_state.json`: per-bond rating history and confirmed events.
- Alert state: per-issuer cooldown timestamps in `check_alerts.py`.

Example check (last successful fetch):

```sh
tail -5 download.log
grep -c . converted_md5.txt
```

## Data quality

Checks applied in transformation and validation:

- Issuer-days with fewer than 3 trades are dropped (`MIN_TRADES`).
- 5-trading-day rolling median per issuer suppresses single-trade noise.
- Issuer classification rules are order-dependent; regression cases
  (Samsung Securities stays securities, KEPCO stays public corporation,
  Kookmin Bank stays bank) guard the ordering.
- External validation against ECOS: the KTB leg of the pipeline matches
  ECOS with MAE 2.4bp over 588 days, confirming collection and parsing
  accuracy.
- Composition artifacts are identified, not smoothed away: the largest
  single-day market widening (2024-10-24, +18bp) was a composition
  change, not a market move.
- Trade-based medians and evaluated prices (Minpyeong) are different
  statistics: a daily trade-based AA- point cannot reproduce the
  evaluated series, so no such indicator is published.

## Verification

No pytest suite yet (see Future enhancements). Current verification:

- `node --check` on every generated inline script before pushing.
- Placeholder sweep: no leftover `/*..._JSON*/` markers in built pages.
- DOM-stub render harness: every event card, chart trace, and marker
  label renders before a push.
- ECOS cross-validation as a standing data test (see Data quality).
- GitHub Pages propagation check: a 404 right after push is treated as
  deploy lag and re-checked before debugging.

## Observability

- Cron reports only on new files or failure; silent on clean success.
- Alert reports list new rating events and spread alerts only.
- Data files are inlined into built pages (never a separate data file),
  because a cached old data file with a new page renders empty sections.

## Current status

- Dashboard data through 2026-10-20. The GCP-side collector stopped
  producing files after that date; the file server itself is healthy.
  Recovery (new SSH key provisioning) is pending operator action.
- Weekend and no-new-data alert suppression is an open question.

## Future enhancements

- Promote the Airflow `bond_monitor_daily` DAG from trial to production
  scheduler.
- pytest suite for `industry_of`, `process_file`, and alert rules.
- PostgreSQL + dbt migration of the raw, staging, analytics, audit
  layers (the file-based layering is designed to map directly).
- DART financials integrated into the dashboard (pending confirmation).
