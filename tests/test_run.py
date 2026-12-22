"""End-to-end tests of the command line run (python -m dq.run) on the synthetic month."""

from __future__ import annotations

import json

from dq import pipeline, run
from tests.test_pipeline import CLEAN_ROWS, DEFECTS, write_month


def run_on(tmp_path) -> tuple[int, dict, str]:
    trips, zones = write_month(tmp_path)
    reports = tmp_path / "reports"
    code = run.main(
        [
            "--trips",
            trips,
            "--zones",
            zones,
            "--db",
            str(tmp_path / "dq.duckdb"),
            "--reports",
            str(reports),
        ]
    )
    result = json.loads((reports / "results.json").read_text(encoding="utf-8"))
    markdown = (reports / "data_quality_report.md").read_text(encoding="utf-8")
    return code, result, markdown


def test_run_writes_consistent_reports_and_succeeds(tmp_path):
    code, result, markdown = run_on(tmp_path)

    assert code == 0
    total = CLEAN_ROWS + 1 + len(DEFECTS) + 1
    assert result["source_rows"] == total
    assert result["clean_rows"] + result["quarantined_rows"] == total
    assert all(c["passed"] for c in result["reconciliation"])
    assert result["files"] == ["yellow_tripdata_2024-01.parquet"]
    # every quarantined row is explained by at least one failed check
    assert sum(r["rows"] for r in result["quarantine_reasons"]) == result["quarantined_rows"]
    assert f"| Source rows | {total:,} |" in markdown
    assert "FAIL" not in markdown


def test_run_fails_when_a_reconciliation_control_breaks(tmp_path, monkeypatch):
    real_reconcile = pipeline.reconcile

    def broken_reconcile(con):
        controls = real_reconcile(con)
        controls[0]["passed"] = False  # as if a row had been lost on the way to the target
        return controls

    monkeypatch.setattr(pipeline, "reconcile", broken_reconcile)
    code, result, markdown = run_on(tmp_path)

    assert code == 1  # CI turns red instead of publishing a wrong report
    assert not result["reconciliation"][0]["passed"]
    assert "FAIL" in markdown
