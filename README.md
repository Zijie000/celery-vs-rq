# job-queue-comparison

A benchmark comparing Celery and RQ task queues using a synthetic financial analysis workload (moving average calculations).

For the full comparison and conclusions, see [`REPORT.md`](./REPORT.md).

## Project Structure

```
job-queue-comparison/
├── celery_demo/
│   ├── tasks.py       # Celery task definitions
│   ├── worker.py      # Helper script to launch workers
│   └── run_test.py    # Submit tasks and measure timing
├── rq_demo/
│   ├── tasks.py        # RQ task definitions
│   ├── worker.py        # Helper script to launch workers
│   └── run_test.py      # Submit tasks and measure timing
├── data/
│   ├── generate_dummy_prices.py  # Generate synthetic stock price data
│   └── analysis.py               # Shared moving average calculation logic
├── financial_api_client/
│   ├── flaky_api.py    # Simulated flaky financial quotes API
│   ├── client.py        # Client with tenacity-based retry + exponential backoff
│   ├── demo.py           # Runnable demo with logging
│   └── test_client.py    # Mock-based tests of the retry behavior
├── etl_pipeline/
│   ├── core.py            # Record, Extractor/Transformer/Loader interfaces, Pipeline
│   ├── extract/           # EquityExtractor, CryptoExtractor (independently swappable)
│   ├── transform/         # Cleaning (dedupe, outliers) and feature (returns, MA) stages
│   ├── load/               # CSVLoader, SQLiteLoader (independently swappable)
│   ├── demo.py             # Runs equities->CSV and crypto->SQLite pipelines
│   └── test_pipeline.py   # Unit tests per stage + a composed-pipeline test
├── report_versioning/
│   ├── store.py         # ReportVersionStore: save / list / rollback / cleanup
│   ├── demo.py           # Runnable demo: daily runs, bad day, rollback, cleanup
│   └── test_store.py    # Tests for versioning, rollback, and retention
├── db_benchmark/
│   ├── benchmark.py     # SQLite vs DuckDB: ingest, queries, pandas, disk
│   ├── chart.py          # Renders comparison.png from results.json
│   ├── comparison.png   # The deliverable chart
│   └── test_benchmark.py
├── graphql_finance/
│   ├── queries/          # Sample GraphQL queries (.graphql)
│   ├── client.py         # GraphQL-over-HTTP client with retry + error handling
│   ├── sources.py        # Aave and Bitquery responses -> DataFrames
│   ├── charts.py          # matplotlib charts
│   ├── demo.py            # CLI: query, save CSVs, render charts
│   └── test_graphql_finance.py
├── requirements.txt
└── REPORT.md            # Full comparison report
```

## Quick Start

### 0. Install dependencies

```bash
# Redis — started via Docker Compose (see docker-compose.yml)
docker compose up -d

pip3 install -r requirements.txt
```

### 1. Test Celery

```bash
cd celery_demo
celery -A tasks worker --loglevel=info --concurrency=4 &
python run_test.py
```

### 2. Test RQ

```bash
cd rq_demo
# Note: --with-scheduler is required; without it, delayed retry tests will time out. See worker.py for details.
rq worker -u redis://localhost:6379/2 --with-scheduler financial_jobs &
python run_test.py
```

Each `run_test.py` runs three test scenarios:
1. Single task: submit → receive result latency
2. Batch of 50 tasks processed concurrently
3. Auto-retry behavior on an intentionally failing task

### 3. Retry mechanism for a flaky financial API

```bash
cd financial_api_client
python3 demo.py          # runs a batch of quote fetches against a simulated flaky API
python3 -m pytest -v     # runs the mock-based retry tests
```

`client.py` wraps calls to a simulated flaky API (`flaky_api.py`) with
[`tenacity`](https://tenacity.readthedocs.io/): retries only on transient
errors (rate limits, 503s, timeouts), exponential backoff with jitter, a
capped attempt count, and logging of each retry attempt and the final
success/failure.

### 4. Modular ETL pipeline framework

```bash
python3 -m etl_pipeline.demo     # runs equities->CSV and crypto->SQLite pipelines
python3 -m pytest etl_pipeline/test_pipeline.py -v
```

`etl_pipeline/` is a small, modular ETL framework for financial time
series data. Each stage is a swappable interface:

- **Extract** (`etl_pipeline/extract/`): `EquityExtractor` and
  `CryptoExtractor` pull synthetic (offline, no API key needed) but
  realistically-shaped price series — retrying transient failures with
  the same `tenacity` backoff policy as `financial_api_client`.
- **Transform** (`etl_pipeline/transform/`): composable cleaning stages
  (`DropInvalidPrices`, `DropDuplicates`, `ClipOutliers`) and feature
  stages (`AddReturns`, `AddMovingAverage`), applied in sequence.
- **Load** (`etl_pipeline/load/`): `CSVLoader` and `SQLiteLoader` persist
  the final records.
- **Pipeline** (`etl_pipeline/core.py`): wires one Extractor, a list of
  Transformers, and one Loader together and runs them in order.

`demo.py` builds two pipelines that share the same `Pipeline` orchestrator
and several transform stages, but use different extractors and loaders —
equities go to a CSV file, crypto goes to a SQLite table — demonstrating
that any stage can be replaced without touching the others.

### 5. File versioning for daily reports

```bash
python3 -m report_versioning.demo
python3 -m pytest report_versioning -v
```

`report_versioning/` stores each generated CSV as a new file,
`<root>/<report>/<report>_<YYYY-MM-DD>_v<NNN>.csv`, and never overwrites:
files are written to a temp file and hard-linked into place, so an existing
version can't be clobbered and readers never see a partial report. `NNN` is
a per-report counter that is never reused.

```python
store = ReportVersionStore("reports", retention=RetentionPolicy(keep_last=7, max_age_days=30))
store.save("daily_metrics", csv_text)         # -> new version, auto-cleans afterwards
store.list_versions("daily_metrics")
store.rollback("daily_metrics", 9)            # copies v009 forward as the new latest
store.cleanup("daily_metrics", dry_run=True)  # preview what would be deleted
```

- **Rollback** is non-destructive: it copies the old version forward as a
  new latest version, so the bad version stays on disk and the rollback can
  itself be rolled back.
- **Cleanup** deletes a version only if it is outside the newest `keep_last`
  *and* older than `max_age_days` (by its date tag, not mtime). The latest
  version is always kept. It runs automatically after save/rollback when a
  retention policy is configured.
- `etl_pipeline.load.VersionedCSVLoader` plugs the store into an ETL
  `Pipeline` in place of `CSVLoader`.

### 6. SQLite vs DuckDB for ad-hoc analysis

```bash
python3 -m db_benchmark.benchmark   # ~30 s; writes results.json + comparison.png
```

![SQLite vs DuckDB](db_benchmark/comparison.png)

Dataset: 630,000 rows of synthetic daily OHLCV (500 symbols × 5 years),
median of 5 warm runs on an 8-core Mac (SQLite 3.45.1, DuckDB 2.0.0). Both
engines are checked to return the same results before anything is timed.
Absolute numbers will vary by machine; the ratios are what to look at.

| | SQLite | DuckDB |
|---|---|---|
| **Setup** | Stdlib, nothing to install, ~30 ms import | `pip install duckdb` (~53 MB), ~85 ms import |
| **Analytical queries** (group-by, window, top-N) | 110–550 ms | 7–115 ms, **2.5–81× faster** |
| **Indexed point lookup** (1 symbol, 1 year) | **~0.2 ms** | ~1 ms |
| **Load 630k rows from a DataFrame** | ~1.0 s | ~0.16 s |
| **Disk** | 46 MB | **12 MB** (CSV: 38 MB) |
| **Query → pandas** (126k rows) | ~300 ms (`read_sql_query`) | ~25 ms (`.df()`) |
| **SQL directly on a DataFrame** | Must copy it into a table first (~1.2 s) | Zero-copy, ~8 ms |

**Takeaways**

- Use DuckDB for exploratory analysis over history: columnar storage and
  vectorised execution win on scans, aggregates and window functions, the
  database is ~4× smaller, and it queries pandas DataFrames and files in place.
- Use SQLite when the workload is small keyed reads/writes (a row-store with
  a primary key is hard to beat) or when you can't add a dependency.
- DuckDB's advantage is not just parallelism: with `SET threads = 1` it is
  still within ~15% of the 8-thread numbers on these queries.

**Caveats:** data is synthetic (random walks), so compression ratios on real
prices will differ; the DuckDB table has no index while SQLite has a
`(symbol, date)` primary key (that is what makes its point lookup fast and its
load slower); only read-heavy single-process use was tested, not concurrent
writers, where SQLite's model is the more mature.

### 7. GraphQL for financial data retrieval

```bash
python3 -m graphql_finance.demo                  # Aave charts, no API key needed
python3 -m graphql_finance.demo --assets USDC WBTC --window LAST_YEAR
export BITQUERY_TOKEN=...                        # optional: adds the Bitquery chart
python3 -m graphql_finance.demo --currency bid:bitcoin --days 7
python3 -m pytest graphql_finance -v             # offline, no network or token
```

Charts (PNG) and the underlying data (CSV) are written to
`graphql_finance/output/`.

| Sample query (`graphql_finance/queries/`) | Returns | Chart |
|---|---|---|
| `aave_markets.graphql` | Every Aave V3 market on a chain: size and rates per asset | `aave_reserves.png` |
| `aave_apy_history.graphql` | Supply and borrow APY history, two aliased fields in one request | `aave_apy_history.png` |
| `bitquery_ohlc.graphql` | Hourly OHLC and volume for one currency | `bitquery_ohlc.png` |

**Status:** the two Aave queries were run against the live API (December 2026).
The Bitquery query follows Bitquery's documented fields but **has not been run
against the live API**, because it needs an account token.

**Providers looked at** (December 2026)

| Provider | Access | Notes |
|---|---|---|
| [Aave](https://api.v3.aave.com/graphql) | No key | Used here. Lending markets and rate history, not exchange prices |
| [Bitquery](https://docs.bitquery.io/docs/authorisation/how-to-use/) | Bearer token | Used here. DEX trades and prices; the docs describe a 7-day free trial, and the pre-aggregated `Trading` cubes keep about 30 days |
| [Morpho](https://docs.morpho.org/api/) | No key | Skipped: its GraphQL API shuts down on January 31, 2027 |
| Balancer (`api-v3.balancer.fi`) | No key | Skipped: a test request timed out after 25 s |

**What we learned about GraphQL here**

- One request can return nested data (markets → assets → rates) with only the
  fields you ask for, and aliases batch related queries.
- Failures often arrive as **HTTP 200 with an `errors` list**, so
  `raise_for_status()` is not enough. `client.py` checks the body.
- A valid query can still return nothing: Aave gives `[]` for an unknown token
  address, and Bitquery documents the same for unsupported candle durations
  (including daily). Both cases are raised as errors here.
- Decimals come back as strings, and history arrives newest first.
- Each provider has its own schema and filter style, so queries do not carry
  over between them.

### 8. Watchlist CLI

```bash
python3 -m watchlist add AAPL MSFT BTC-USD   # unknown tickers are rejected
python3 -m watchlist refresh                 # fetch latest prices + summary stats
python3 -m watchlist refresh --csv watchlist.csv
python3 -m watchlist show                    # last fetched data, no network
python3 -m watchlist export watchlist.csv
python3 -m watchlist remove MSFT
python3 -m pytest watchlist -v               # offline tests
```

The list and the last fetched quotes are stored in `~/.watchlist.json`
(override with `--file` or `$WATCHLIST_FILE`). Prices come from Yahoo Finance's
chart endpoint: no API key, but it is unofficial, may rate-limit or change
without notice, and prices can be delayed. If a fetch fails, `refresh` keeps
the previous quote, warns, and exits with status 1.
