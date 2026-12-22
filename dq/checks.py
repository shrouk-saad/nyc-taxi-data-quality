"""Declarative data quality checks.

Row-level checks are SQL predicates evaluated on every trip: the predicate is
TRUE when the row FAILS the check.
  * severity "error": the row is quarantined and excluded from the clean fact table
  * severity "warn":  the row is kept but counted and reported
Dataset-level checks (duplicates, volume) run once on the whole table.

Domains follow the TLC yellow trip data dictionary (March 2024 edition).
"""

from __future__ import annotations

from dataclasses import dataclass

VALID_VENDORS = (1, 2, 6, 7)
VALID_RATECODES = (1, 2, 3, 4, 5, 6, 99)
VALID_PAYMENT_TYPES = (0, 1, 2, 3, 4, 5, 6)


@dataclass(frozen=True)
class RowCheck:
    name: str
    category: str
    severity: str  # "error" or "warn"
    predicate: str
    description: str


BASE_COMPONENTS = (
    "fare_amount + extra + mta_tax + tip_amount + tolls_amount + improvement_surcharge"
)
SURCHARGES = "coalesce(congestion_surcharge, 0) + coalesce(airport_fee, 0)"
# Naive rule from the data dictionary: total = every amount column.
NAIVE_TOTAL = f"{BASE_COMPONENTS} + {SURCHARGES}"
# Profiling showed that vendor 1 already folds the congestion surcharge and the
# airport fee into `extra`, while the other vendors report them separately.
VENDOR_AWARE_TOTAL = f"{BASE_COMPONENTS} + case when VendorID = 1 then 0 else {SURCHARGES} end"

ROW_CHECKS: list[RowCheck] = [
    # --- timeliness / validity of timestamps
    RowCheck(
        "pickup_outside_file_month",
        "validity",
        "error",
        "date_trunc('month', tpep_pickup_datetime) <> file_month",
        "Pickup timestamp outside the month the file is published for",
    ),
    RowCheck(
        "dropoff_before_pickup",
        "validity",
        "error",
        "tpep_dropoff_datetime < tpep_pickup_datetime",
        "Dropoff happens before pickup",
    ),
    RowCheck(
        "duration_over_24h",
        "validity",
        "error",
        "tpep_dropoff_datetime - tpep_pickup_datetime > interval 24 hour",
        "Trip lasting more than 24 hours",
    ),
    # --- referential integrity against the zone lookup
    RowCheck(
        "unknown_pickup_zone",
        "integrity",
        "error",
        "PULocationID not in (select LocationID from zones)",
        "Pickup zone not found in the taxi zone lookup",
    ),
    RowCheck(
        "unknown_dropoff_zone",
        "integrity",
        "error",
        "DOLocationID not in (select LocationID from zones)",
        "Dropoff zone not found in the taxi zone lookup",
    ),
    # --- domain checks (data dictionary)
    RowCheck(
        "invalid_vendor",
        "validity",
        "error",
        f"VendorID is null or VendorID not in {VALID_VENDORS}",
        "VendorID outside the data dictionary",
    ),
    RowCheck(
        "invalid_ratecode",
        "validity",
        "warn",
        f"RatecodeID not in {VALID_RATECODES}",
        "RatecodeID outside the data dictionary (nulls are counted separately)",
    ),
    RowCheck(
        "invalid_payment_type",
        "validity",
        "warn",
        f"payment_type is null or payment_type not in {VALID_PAYMENT_TYPES}",
        "payment_type outside the data dictionary",
    ),
    # --- amounts
    RowCheck(
        "negative_fare",
        "validity",
        "error",
        "fare_amount < 0",
        "Negative fare amount (reversals mixed into trip records)",
    ),
    RowCheck(
        "total_amount_mismatch",
        "consistency",
        "error",
        f"abs(total_amount - ({VENDOR_AWARE_TOTAL})) > 0.01",
        "total_amount differs from the sum of its components (vendor-aware rule) by more than 1 cent",
    ),
    # --- completeness and plausibility (kept, but reported)
    RowCheck(
        "passenger_count_null",
        "completeness",
        "warn",
        "passenger_count is null",
        "Missing passenger count",
    ),
    RowCheck("ratecode_null", "completeness", "warn", "RatecodeID is null", "Missing rate code"),
    RowCheck(
        "passenger_count_zero",
        "validity",
        "warn",
        "passenger_count = 0",
        "Trip recorded with zero passengers",
    ),
    RowCheck(
        "zero_distance", "validity", "warn", "trip_distance <= 0", "Trip distance zero or negative"
    ),
    RowCheck(
        "distance_over_200_miles",
        "validity",
        "warn",
        "trip_distance > 200",
        "Implausible trip distance (> 200 miles)",
    ),
    RowCheck(
        "zone_unknown_or_outside_nyc",
        "integrity",
        "warn",
        "PULocationID in (264, 265) or DOLocationID in (264, 265)",
        "Zone 264/265 (unknown / outside NYC) used for pickup or dropoff",
    ),
]

ERROR_CHECKS = [c for c in ROW_CHECKS if c.severity == "error"]
