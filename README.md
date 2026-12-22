# Data quality and reconciliation on 9.5 million NYC taxi trips

[![data quality](https://github.com/shrouk-saad/nyc-taxi-data-quality/actions/workflows/ci.yml/badge.svg)](https://github.com/shrouk-saad/nyc-taxi-data-quality/actions/workflows/ci.yml)

## The problem

Before a dataset feeds a revenue dashboard, someone has to answer three questions:
**Can I trust each row? Did I lose or invent anything on the way? Can I prove it?**

This project answers them for the public NYC yellow taxi trip records (Q1 2024, 9,554,778 rows):
an automated validation suite flags every faulty row, quarantines the ones that would distort the
numbers, builds a clean fact table and a daily mart, and **reconciles source and targets to the
row and to the cent**. Every figure below comes from [`reports/data_quality_report.md`](reports/data_quality_report.md),
which the code regenerates on each run.

## Architecture

```mermaid
flowchart LR
    A[NYC TLC open data<br/>3 monthly Parquet files<br/>+ zone lookup] -->|dq/download.py| B[(trips<br/>9.55 M rows)]
    B --> C{16 row-level checks<br/>+ 3 dataset checks}
    C -->|no error| D[fct_trips_clean]
    C -->|at least one error| E[trips_quarantine<br/>+ list of failed checks]
    D --> F[agg_daily_trips]
    B & D & E & F --> G{5 reconciliation controls}
    G --> H[reports/<br/>markdown + JSON]
```

- **Row-level checks** are declared once in [`dq/checks.py`](dq/checks.py) as SQL predicates with a
  category (validity, integrity, consistency, completeness) and a severity:
  `error` = quarantined, `warn` = kept and reported.
- **Dataset-level checks**: exact duplicate rows, duplicates on the natural key
  (vendor, pickup, dropoff, zones), days with abnormally low volume.
- **Reconciliation controls** (exact, money in integer cents): source rows = clean + quarantine;
  no trip in both; source amount = clean + quarantine amount; daily mart trips and revenue = clean fact.
  The run exits with an error if any control fails, so CI goes red.

Stack: Python, DuckDB SQL, pytest, GitHub Actions.

## Run it in 3 commands

```bash
pip install -r requirements.txt
python -m dq.download      # Q1 2024 trips (about 160 MB) + taxi zone lookup
python -m dq.run           # checks, split, mart, reconciliation, report
```

`python -m pytest -q --cov` runs the tests (offline, synthetic data) with coverage, and `make lint`
checks the code with ruff. Development tools are in `requirements-dev.txt`. A `Makefile` wraps everything.

## Key numbers (measured on the last local run, 18 December 2026)

| Metric | Value |
|---|---:|
| Rows checked | **9,554,778** |
| Checks | 16 row-level + 3 dataset-level + 5 reconciliation controls |
| Clean rows | 8,740,695 (91.48%) |
| Quarantined rows | **814,083 (8.52%)**, each with the list of checks it failed |
| Reconciliation | **5 / 5 controls pass**, to the cent (USD 256,692,913.53 in = out) |
| Full run time | **16.9 s** on a laptop |
| Tests | **9 pytest tests** (7 unit, 2 end-to-end), all passing, **99%** coverage of the run logic, 81% of the package |

## Issues actually found in the data

| Finding | Rows |
|---|---:|
| Total amount not equal to the sum of its components (vendor-aware rule, see below) | 698,158 |
| Missing passenger count and rate code, all on the same records (payment type 0) | 751,962 |
| Zero or negative trip distance | 215,764 |
| Negative fares (reversals stored as trips) | 136,567 |
| Zero passengers | 105,931 |
| Extra rows sharing the same vendor, timestamps and zones as another row | 101,646 |
| Pickup or dropoff in zone 264/265 (unknown / outside NYC) | 95,875 |
| Dropoff before pickup | 180 |
| Distance over 200 miles | 170 |
| Pickup outside the file's month (oldest: 31 December 2002) | 56 |
| Trips longer than 24 hours | 48 |

**The most interesting one:** a naive rule "total = sum of all amount columns" flags
2,659,608 rows (27.8%). Profiling by vendor showed that for vendor 1, only 181,374 of 2,334,226
totals match that rule, but 2,142,824 match once the congestion surcharge and airport fee are
left out: they appear to be folded into `extra`. With a vendor-aware rule the inconsistent rows
drop to 698,158, and 681,236 of those are payment type 0 records whose total is exactly $2.50
above their components. That is a systematic pattern to raise with the data provider, not noise.
A data quality rule is only as good as the profiling behind it.

## How the checks themselves are tested

[`tests/test_pipeline.py`](tests/test_pipeline.py) builds a tiny synthetic month with **one row per
defect** and proves that each check catches its row, that valid rows (including the vendor 1
convention) pass every check, that clean + quarantine reconcile, and that deleting a single row
from the clean table makes the reconciliation fail.

[`tests/test_run.py`](tests/test_run.py) runs the whole command (`python -m dq.run`) on that
synthetic month: the reports are written and consistent (clean + quarantined = source, every
quarantined row explained), and a broken reconciliation control makes the run exit with code 1.
Only `dq/download.py`, which needs the network, is not covered by tests.

## CI

`.github/workflows/ci.yml`: lint and formatting (ruff), then the tests with a coverage floor of
80%, then download (cached) and a full run on the real data; the report is uploaded as a build
artifact.

## Data source and licence

- Data: [TLC Trip Record Data](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page),
  NYC Taxi & Limousine Commission, public data. Downloaded at run time, not stored in this repository.
- Code: MIT licence.

## Author

Shrouk Saad, Data Engineer / Analytics Engineer (SQL, dbt, Snowflake, Python, Power BI).
[LinkedIn](https://www.linkedin.com/in/s-shrouk/)
