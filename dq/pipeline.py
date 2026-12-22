"""Load -> check -> split (clean / quarantine) -> aggregate -> reconcile."""

from __future__ import annotations

from pathlib import Path

import duckdb

from dq.checks import ERROR_CHECKS, ROW_CHECKS

NATURAL_KEY = "VendorID, tpep_pickup_datetime, tpep_dropoff_datetime, PULocationID, DOLocationID"
SOURCE_COLUMNS = "* exclude (trip_id, file_month)"
CENTS = "sum(cast(round(total_amount * 100) as bigint))"


def load(con: duckdb.DuckDBPyConnection, trips_glob: str, zones_csv: str | Path) -> int:
    """Load raw trips and zones; each trip gets a technical id and its file month."""
    con.execute(
        f"create or replace table zones as select * from read_csv('{Path(zones_csv).as_posix()}', header = true)"
    )
    con.execute(f"""
        create or replace table trips as
        select
            row_number() over ()                                        as trip_id,
            strptime(regexp_extract(filename, '(\\d{{4}}-\\d{{2}})', 1) || '-01', '%Y-%m-%d') as file_month,
            * exclude (filename)
        from read_parquet('{trips_glob}', union_by_name = true, filename = true)
    """)
    return con.execute("select count(*) from trips").fetchone()[0]


def run_row_checks(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    """Evaluate every row check once and store one boolean flag per check."""
    flags = ",\n".join(f"coalesce({c.predicate}, false) as {c.name}" for c in ROW_CHECKS)
    con.execute(f"create or replace table trip_flags as select trip_id, {flags} from trips")
    sums = ", ".join(f"count(*) filter (where {c.name})" for c in ROW_CHECKS)
    counts = con.execute(f"select {sums} from trip_flags").fetchone()
    return {c.name: int(n) for c, n in zip(ROW_CHECKS, counts, strict=True)}


def run_dataset_checks(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    exact_dupes = con.execute(f"""
        select count(*) - (select count(*) from (select distinct {SOURCE_COLUMNS} from trips))
        from trips
    """).fetchone()[0]
    key_dupes = con.execute(f"""
        select coalesce(sum(n - 1), 0) from (
            select count(*) as n from trips group by {NATURAL_KEY} having count(*) > 1
        )
    """).fetchone()[0]
    # Volume: days of the published month whose trip count is below half the median day.
    low_volume_days = con.execute("""
        with daily as (
            select cast(tpep_pickup_datetime as date) as d, count(*) as n
            from trips
            where date_trunc('month', tpep_pickup_datetime) = file_month
            group by 1
        )
        select count(*) from daily where n < 0.5 * (select median(n) from daily)
    """).fetchone()[0]
    return {
        "exact_duplicate_rows": int(exact_dupes),
        "duplicate_natural_key_rows": int(key_dupes),
        "low_volume_days": int(low_volume_days),
    }


def split(con: duckdb.DuckDBPyConnection) -> tuple[int, int]:
    """Clean fact table and quarantine table with the list of failed error checks."""
    any_error = " or ".join(f"f.{c.name}" for c in ERROR_CHECKS)
    reasons = ", ".join(f"case when f.{c.name} then '{c.name}' end" for c in ERROR_CHECKS)
    con.execute(f"""
        create or replace table fct_trips_clean as
        select t.* from trips t join trip_flags f using (trip_id) where not ({any_error})
    """)
    con.execute(f"""
        create or replace table trips_quarantine as
        select t.*, [x for x in [{reasons}] if x is not null] as failed_checks
        from trips t join trip_flags f using (trip_id) where {any_error}
    """)
    clean = con.execute("select count(*) from fct_trips_clean").fetchone()[0]
    quarantined = con.execute("select count(*) from trips_quarantine").fetchone()[0]
    return clean, quarantined


def build_daily_mart(con: duckdb.DuckDBPyConnection) -> int:
    con.execute("""
        create or replace table agg_daily_trips as
        select
            cast(tpep_pickup_datetime as date)   as trip_date,
            count(*)                             as trips,
            -- money is aggregated in integer cents so reconciliation can be exact
            sum(cast(round(total_amount * 100) as bigint))  as revenue_cents,
            round(sum(trip_distance), 2)         as distance_miles,
            sum(cast(round(tip_amount * 100) as bigint))    as tips_cents
        from fct_trips_clean
        group by 1
    """)
    return con.execute("select count(*) from agg_daily_trips").fetchone()[0]


def reconcile(con: duckdb.DuckDBPyConnection) -> list[dict]:
    """Source-vs-target controls. Every control must hold exactly (cents for money)."""
    q = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    controls = [
        (
            "row count: source = clean + quarantine",
            q("select count(*) from trips"),
            q(
                "select (select count(*) from fct_trips_clean) + (select count(*) from trips_quarantine)"
            ),
        ),
        (
            "trip ids: no id in both clean and quarantine",
            0,
            q("select count(*) from fct_trips_clean c join trips_quarantine q using (trip_id)"),
        ),
        (
            "total_amount in cents: source = clean + quarantine",
            q(f"select {CENTS} from trips"),
            q(
                f"select (select {CENTS} from fct_trips_clean)"
                f" + (select coalesce({CENTS}, 0) from trips_quarantine)"
            ),
        ),
        (
            "daily mart trips = clean fact rows",
            q("select count(*) from fct_trips_clean"),
            q("select sum(trips) from agg_daily_trips"),
        ),
        (
            "daily mart revenue in cents = clean fact revenue",
            q(f"select {CENTS} from fct_trips_clean"),
            q("select sum(revenue_cents) from agg_daily_trips"),
        ),
    ]
    results = []
    for name, expected, actual in controls:
        expected, actual = int(expected or 0), int(actual or 0)
        results.append(
            {"control": name, "expected": expected, "actual": actual, "passed": expected == actual}
        )
    return results
