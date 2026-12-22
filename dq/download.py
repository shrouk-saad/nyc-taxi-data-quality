"""Download NYC TLC yellow taxi trip files and the taxi zone lookup.

Source: NYC Taxi & Limousine Commission, TLC Trip Record Data
https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page
Files already on disk are skipped (idempotent).
"""

from __future__ import annotations

import argparse
import logging
import urllib.request
from pathlib import Path

TRIPS_URL = "https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_{month}.parquet"
ZONES_URL = "https://d37ci6vzurychx.cloudfront.net/misc/taxi_zone_lookup.csv"
DEFAULT_MONTHS = ["2024-01", "2024-02", "2024-03"]

log = logging.getLogger(__name__)


def fetch(url: str, target: Path) -> None:
    if target.exists() and target.stat().st_size > 0:
        log.info("already present: %s", target.name)
        return
    tmp = target.with_suffix(target.suffix + ".part")
    with urllib.request.urlopen(url, timeout=300) as resp, open(tmp, "wb") as out:
        while chunk := resp.read(1 << 20):
            out.write(chunk)
    tmp.replace(target)
    log.info("downloaded %s (%.1f MB)", target.name, target.stat().st_size / 1e6)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--months", nargs="+", default=DEFAULT_MONTHS)
    parser.add_argument("--out", type=Path, default=Path("data/raw"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args.out.mkdir(parents=True, exist_ok=True)
    fetch(ZONES_URL, args.out / "taxi_zone_lookup.csv")
    for month in args.months:
        fetch(TRIPS_URL.format(month=month), args.out / f"yellow_tripdata_{month}.parquet")


if __name__ == "__main__":
    main()
