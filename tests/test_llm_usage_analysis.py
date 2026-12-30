from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "analyze_llm_usage.py"
SPEC = importlib.util.spec_from_file_location("analyze_llm_usage", SCRIPT)
assert SPEC and SPEC.loader
usage_report = importlib.util.module_from_spec(SPEC)
sys.modules["analyze_llm_usage"] = usage_report
SPEC.loader.exec_module(usage_report)


def _audit(
    *,
    stage: str,
    status: str,
    outcome: str,
    latency_ms: float | None = None,
    usage: dict[str, int] | None = None,
    retry_count: int = 0,
    attempt_count: int | None = 1,
    attempt_id: str | None = None,
    attempt_state: str = "COMPLETED",
) -> dict:
    return {
        "stage": stage,
        "outcome": outcome,
        "provider_call_status": status,
        "attempt_state": attempt_state,
        "latency_ms": latency_ms,
        "usage": usage,
        "retry_count": retry_count,
        "attempt_count": attempt_count,
        "attempt_id": attempt_id,
    }


def _write_database(path: Path, runs: list[dict]) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            """
            CREATE TABLE combat_skillkit_generation_runs (
                run_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                audit_json TEXT NOT NULL,
                brief TEXT NOT NULL DEFAULT ''
            )
            """
        )
        connection.executemany(
            "INSERT INTO combat_skillkit_generation_runs "
            "(run_id, status, provider, model, created_at, updated_at, audit_json, brief) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    run["run_id"],
                    run.get("status", "FAILED"),
                    run["provider"],
                    run["model"],
                    run.get("created_at", "2026-11-01T00:00:00+00:00"),
                    run.get("updated_at", "2026-11-01T00:01:00+00:00"),
                    json.dumps(run["audits"]),
                    run.get("brief", "SECRET_PROMPT_MARKER"),
                )
                for run in runs
            ],
        )
        connection.commit()
    finally:
        connection.close()


@pytest.fixture()
def database(tmp_path: Path) -> Path:
    path = tmp_path / "studio.db"
    _write_database(
        path,
        [
            {
                "run_id": "run-alpha",
                "provider": "alpha",
                "model": "m1",
                "audits": [
                    _audit(
                        stage="core",
                        status="RESPONSE_RECEIVED",
                        outcome="SUCCEEDED",
                        latency_ms=1000,
                        usage={"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
                        attempt_id="a1",
                    ),
                    _audit(
                        stage="skills",
                        status="RESPONSE_RECEIVED",
                        outcome="FAILED",
                        latency_ms=2000,
                        usage={"input_tokens": 200, "output_tokens": 100, "total_tokens": 300},
                        retry_count=1,
                        attempt_id="a2",
                    ),
                    _audit(
                        stage="skills",
                        status="PROVIDER_ERROR",
                        outcome="FAILED",
                        latency_ms=500,
                        attempt_id="a3",
                    ),
                    # Reservation replaced by a completed attempt; must count once.
                    _audit(
                        stage="names",
                        status="UNKNOWN",
                        outcome="IN_PROGRESS",
                        attempt_id="a4",
                        attempt_state="STARTING",
                    ),
                    _audit(
                        stage="names",
                        status="RESPONSE_RECEIVED",
                        outcome="SUCCEEDED",
                        attempt_id="a4",
                    ),
                    # Completed internal failure without provider metadata/usage.
                    _audit(
                        stage="names",
                        status="UNKNOWN",
                        outcome="FAILED",
                        attempt_id="a5",
                    ),
                ],
            },
            {
                "run_id": "run-beta",
                "provider": "beta",
                "model": "m2",
                "audits": [
                    _audit(
                        stage="core",
                        status="RESPONSE_RECEIVED",
                        outcome="SUCCEEDED",
                        latency_ms=3000,
                        usage={"input_tokens": 400, "output_tokens": 200, "total_tokens": 600},
                        attempt_id="b1",
                    )
                ],
            },
        ],
    )
    return path


def test_report_aggregates_usage_latency_and_cached_unknown(database: Path) -> None:
    report = usage_report.build_report(database)

    assert report["runs"] == 2
    assert report["provider_calls"] == 5
    assert report["cached_usage_status"] == "UNKNOWN"

    alpha = next(item for item in report["models"] if item["provider"] == "alpha")
    assert alpha["calls"] == 4  # a1, a2, a3 and the completed a4; a5 has no call evidence
    assert alpha["provider_success"] == 3
    assert alpha["provider_failure"] == 1
    assert alpha["provider_unknown"] == 0
    assert alpha["retries"] == 1
    assert alpha["input_tokens"] == 300
    assert alpha["input_tokens_known"] == "2/4"
    assert alpha["output_tokens"] == 150
    assert alpha["cached_input_tokens"] is None
    assert alpha["cached_known"] == "0/4"
    assert alpha["latency_sum_ms"] == 3500
    assert alpha["latency_known"] == "3/4"
    assert alpha["latency_avg_ms"] == pytest.approx(1166.667, abs=0.001)
    assert alpha["cost"] is None
    assert alpha["cost_status"] == "UNAVAILABLE_NO_PRICES"


def test_report_groups_by_model_and_prices_compute_cost(database: Path) -> None:
    prices = {
        "alpha": {"m1": {"input_per_million": 1.0, "output_per_million": 2.0}},
        "beta": {"m2": {"input_per_million": 3.0, "output_per_million": 4.0}},
    }
    report = usage_report.build_report(database, prices=prices)

    beta = next(item for item in report["models"] if item["model"] == "m2")
    assert beta["cost"] == pytest.approx(0.002)
    assert beta["cost_status"] == "COMPLETE"

    alpha = next(item for item in report["models"] if item["model"] == "m1")
    assert alpha["cost"] is None  # a3/a4 have no usage, so the total is not fabricated
    assert alpha["cost_status"] == "INCOMPLETE"


def test_missing_usage_and_unknown_cached_are_not_zero(database: Path) -> None:
    report = usage_report.build_report(database)
    alpha = next(item for item in report["models"] if item["provider"] == "alpha")

    assert alpha["input_tokens"] == 300  # not 300 + 0 for the calls that omitted usage
    assert alpha["input_tokens_known"] == "2/4"
    assert alpha["cached_input_tokens"] is None
    assert alpha["cached_known"] == "0/4"
    assert alpha["cost"] is None


def test_task_span_and_stage_breakdown(database: Path) -> None:
    report = usage_report.build_report(database)
    task = next(item for item in report["tasks"] if item["run_id"] == "run-alpha")

    assert task["record_span_ms"] == 60_000
    assert task["latency_sum_ms"] == 3500
    assert task["calls"] == 4
    stages = {item["stage"]: item for item in report["stages"]}
    assert stages["core"]["calls"] == 2
    assert stages["skills"]["calls"] == 2
    assert stages["skills"]["input_tokens"] == 200


def test_cached_tokens_use_the_cached_price_when_reported() -> None:
    call = {
        "provider": "p",
        "model": "m",
        "usage": {"input_tokens": 1000, "output_tokens": 0, "cached_input_tokens": 400},
    }
    prices = {
        "p": {
            "m": {
                "input_per_million": 2.0,
                "output_per_million": 1.0,
                "cached_input_per_million": 1.0,
            }
        }
    }

    assert usage_report._call_cost(call, prices) == pytest.approx((600 * 2 + 400 * 1) / 1_000_000)


def test_report_text_does_not_leak_brief_or_prompt_content(database: Path) -> None:
    text = usage_report.format_text(usage_report.build_report(database))
    payload = json.dumps(usage_report.build_report(database), ensure_ascii=False)

    assert "SECRET_PROMPT_MARKER" not in text
    assert "SECRET_PROMPT_MARKER" not in payload


def test_database_is_read_only(database: Path) -> None:
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    usage_report.build_report(database)
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before


def test_missing_audit_table_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "empty.db"
    sqlite3.connect(path).close()
    with pytest.raises(usage_report.AnalysisError, match="combat_skillkit_generation_runs"):
        usage_report.build_report(path)
