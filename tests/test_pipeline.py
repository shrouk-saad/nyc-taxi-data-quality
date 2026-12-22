"""Unit tests on a tiny synthetic month: one row per defect, so every check is
proven to catch exactly what it is meant to catch (and nothing else)."""

from __future__ import annotations

from datetime import datetime, timedelta

import duckdb
import pandas as pd
import pytest

from dq import pipeline
from dq.checks import ROW_CHECKS

T0 = datetime(2024, 1, 10, 8, 0)


def trip(**overrides) -> dict:
    """A valid vendor-2 trip whose total equals the sum of its components."""
    row = dict(
        VendorID=2,
        tpep_pickup_datetime=T0,
        tpep_dropoff_datetime=T0 + timedelta(minutes=15),
        passenger_count=1,
        trip_distance=2.0,
        RatecodeID=1,
        store_and_fwd_flag="N",
        PULocationID=10,
        DOLocationID=20,
        payment_type=1,
        fare_amount=10.0,
        extra=1.0,
        mta_tax=0.5,
        tip_amount=2.0,
        tolls_amount=0.0,
        improvement_surcharge=1.0,
        congestion_surcharge=2.5,
        Airport_fee=0.0,
    )
    row.update(overrides)
    if "total_amount" not in overrides:
        surcharges = (
            0
            if row["VendorID"] == 1
            else (row["congestion_surcharge"] or 0) + (row["Airport_fee"] or 0)
        )
        row["total_amount"] = round(
            row["fare_amount"]
            + row["extra"]
            + row["mta_tax"]
            + row["tip_amount"]
            + row["tolls_amount"]
            + row["improvement_surcharge"]
            + surcharges,
            2,
        )
    return row


# name of the check expected to fire -> the faulty row
DEFECTS = {
    "pickup_outside_file_month": trip(
        tpep_pickup_datetime=datetime(2023, 12, 31, 23, 0),
        tpep_dropoff_datetime=datetime(2023, 12, 31, 23, 20),
    ),
    "dropoff_before_pickup": trip(tpep_dropoff_datetime=T0 - timedelta(minutes=5)),
    "duration_over_24h": trip(tpep_dropoff_datetime=T0 + timedelta(hours=30)),
    "unknown_pickup_zone": trip(PULocationID=999),
    "unknown_dropoff_zone": trip(DOLocationID=999),
    "invalid_vendor": trip(VendorID=9),
    "invalid_ratecode": trip(RatecodeID=7),
    "invalid_payment_type": trip(payment_type=8),
    "negative_fare": trip(
        fare_amount=-10.0,
        extra=0.0,
        mta_tax=0.0,
        tip_amount=0.0,
        improvement_surcharge=0.0,
        congestion_surcharge=0.0,
    ),
    "total_amount_mismatch": trip(total_amount=99.0),
    "passenger_count_zero": trip(passenger_count=0),
    "zero_distance": trip(trip_distance=0.0),
    "distance_over_200_miles": trip(trip_distance=350.0),
    "zone_unknown_or_outside_nyc": trip(DOLocationID=265),
}
CLEAN_ROWS = 5


def write_month(folder) -> tuple[str, str]:
    """Write the synthetic month and the zone lookup; return their paths."""
    rows = [
        trip(
            tpep_pickup_datetime=T0 + timedelta(days=i),
            tpep_dropoff_datetime=T0 + timedelta(days=i, minutes=10),
        )
        for i in range(CLEAN_ROWS)
    ]
    rows.append(
        trip(VendorID=1, extra=3.5)
    )  # vendor 1: surcharge folded into extra, total is still right
    rows += list(DEFECTS.values())
    rows.append(
        trip(passenger_count=None, RatecodeID=None, payment_type=0)
    )  # both completeness checks
    df = pd.DataFrame(rows).astype({"passenger_count": "Int64", "RatecodeID": "Int64"})
    df.to_parquet(folder / "yellow_tripdata_2024-01.parquet", index=False)
    zones = pd.DataFrame(
        {"LocationID": list(range(1, 266)), "Borough": "x", "Zone": "x", "service_zone": "x"}
    )
    zones.to_csv(folder / "zones.csv", index=False)
    return (folder / "yellow_tripdata_*.parquet").as_posix(), (folder / "zones.csv").as_posix()


@pytest.fixture()
def con(tmp_path):
    trips, zones = write_month(tmp_path)
    c = duckdb.connect()
    pipeline.load(c, trips, zones)
    yield c
    c.close()


def test_load_counts_every_row(con):
    assert (
        con.execute("select count(*) from trips").fetchone()[0] == CLEAN_ROWS + 1 + len(DEFECTS) + 1
    )


def test_each_defect_is_caught_by_its_check(con):
    counts = pipeline.run_row_checks(con)
    for name in DEFECTS:
        assert counts[name] >= 1, f"{name} did not fire"
    assert counts["passenger_count_null"] == 1
    assert counts["ratecode_null"] == 1


def test_valid_rows_pass_every_check(con):
    pipeline.run_row_checks(con)
    flags = " or ".join(c.name for c in ROW_CHECKS)
    failing_valid = con.execute(
        f"select count(*) from trip_flags where trip_id <= {CLEAN_ROWS + 1} and ({flags})"
    )
    assert failing_valid.fetchone()[0] == 0


def test_vendor_1_convention_is_not_a_mismatch(con):
    counts = pipeline.run_row_checks(con)
    assert counts["total_amount_mismatch"] == 1  # only the row built with total_amount=99


def test_split_and_reconciliation(con):
    pipeline.run_row_checks(con)
    clean, quarantined = pipeline.split(con)
    pipeline.build_daily_mart(con)
    total = con.execute("select count(*) from trips").fetchone()[0]
    assert clean + quarantined == total
    assert all(c["passed"] for c in pipeline.reconcile(con))
    reasons = con.execute(
        "select failed_checks from trips_quarantine where PULocationID = 999"
    ).fetchone()[0]
    assert reasons == ["unknown_pickup_zone"]


def test_reconciliation_detects_a_lost_row(con):
    pipeline.run_row_checks(con)
    pipeline.split(con)
    pipeline.build_daily_mart(con)
    con.execute("delete from fct_trips_clean where trip_id = 1")  # simulate a load bug
    failed = [c["control"] for c in pipeline.reconcile(con) if not c["passed"]]
    assert any("row count" in f for f in failed)
    assert any("total_amount" in f for f in failed)


def test_dataset_checks_find_duplicates(con):
    before = pipeline.run_dataset_checks(con)
    assert before["exact_duplicate_rows"] == 0
    con.execute(
        "insert into trips select 1000 + trip_id, * exclude (trip_id) from trips where trip_id = 1"
    )
    after = pipeline.run_dataset_checks(con)
    assert after["exact_duplicate_rows"] == 1
    assert after["duplicate_natural_key_rows"] == before["duplicate_natural_key_rows"] + 1
