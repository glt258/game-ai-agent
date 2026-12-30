"""Read-only LLM usage, latency and optional cost report.

Data source is the existing persisted Combat Designer generation-run audit:
``combat_skillkit_generation_runs.audit_json``. Each provider call written by
``_stage_invocation_audit`` carries provider, model, stage, outcome,
provider_call_status, latency_ms, retry_count, attempt_count and usage.
Older rows may omit fields; missing values stay unknown and are never counted
as zero.

Prices are not bundled and are never guessed. Pass a JSON file to enable cost:

    {"<provider>": {"<model>": {"input_per_million": 0.27,
                                "output_per_million": 1.10}}}

Optional ``cached_input_per_million`` is accepted when an audit reports cached
tokens; current audits do not, so cached usage is reported as unknown.

The database is opened with SQLite ``mode=ro``; the report never writes.
Example:

    py scripts/analyze_llm_usage.py --database <studio.db>
    py scripts/analyze_llm_usage.py --database <studio.db> --prices prices.json --json
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from statistics import fmean
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from runtime_paths import resolve_database_path  # noqa: E402

_CALLED_STATUSES = {"RESPONSE_RECEIVED", "PROVIDER_ERROR", "TRANSPORT_ERROR", "TIMEOUT"}
_SKIPPED_STATUSES = {"NOT_CALLED", "NOT_REQUIRED"}
_PRICE_KEYS = ("input_per_million", "output_per_million")


class AnalysisError(RuntimeError):
    """The database cannot be read as a Studio generation-run store."""


def _connect_read_only(path: Path) -> sqlite3.Connection:
    path = path.resolve(strict=False)
    if not path.is_file():
        raise AnalysisError(f"Database not found: {path}")
    try:
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    except sqlite3.Error as error:
        raise AnalysisError(f"Cannot open database read-only: {path}") from error
    connection.row_factory = sqlite3.Row
    return connection


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number < 0 or number != number or number in {float("inf"), float("-inf")}:
        return None
    return number


def _integer(value: Any) -> int | None:
    number = _number(value)
    return int(number) if number is not None and number.is_integer() else None


def _usage(value: Any) -> dict[str, int | None] | None:
    if not isinstance(value, Mapping):
        return None
    result: dict[str, int | None] = {}
    for key in ("input_tokens", "output_tokens", "total_tokens", "cached_input_tokens"):
        result[key] = _integer(value.get(key))
    details = value.get("prompt_tokens_details")
    if result["cached_input_tokens"] is None and isinstance(details, Mapping):
        result["cached_input_tokens"] = _integer(details.get("cached_tokens"))
    if all(result[key] is None for key in ("input_tokens", "output_tokens", "total_tokens")):
        return None
    return result


def _load_runs(
    connection: sqlite3.Connection,
    *,
    run_id: str | None = None,
    since: str | None = None,
) -> list[sqlite3.Row]:
    clauses: list[str] = []
    values: list[str] = []
    if run_id:
        clauses.append("run_id = ?")
        values.append(run_id)
    if since:
        clauses.append("substr(created_at, 1, 10) >= ?")
        values.append(since)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    try:
        return list(
            connection.execute(
                "SELECT run_id, status, provider, model, created_at, updated_at, audit_json "
                f"FROM combat_skillkit_generation_runs{where} ORDER BY created_at",
                values,
            )
        )
    except sqlite3.OperationalError as error:
        raise AnalysisError(
            "Database has no combat_skillkit_generation_runs table; "
            "this is not a Studio database or it predates the audit format."
        ) from error


def _called(entry: Mapping[str, Any]) -> bool:
    status = entry.get("provider_call_status")
    if status in _SKIPPED_STATUSES:
        return False
    if status in _CALLED_STATUSES:
        return True
    # UNKNOWN without latency/usage carries no evidence that a provider call
    # happened; it is an internal audit entry, not a call.
    return entry.get("latency_ms") is not None or entry.get("usage") is not None


def _call_from_audit(entry: Mapping[str, Any]) -> dict[str, Any] | None:
    if not _called(entry):
        return None
    usage = _usage(entry.get("usage"))
    status = entry.get("provider_call_status")
    outcome = entry.get("outcome")
    if status == "RESPONSE_RECEIVED":
        provider_result = "success"
    elif status in _CALLED_STATUSES:
        provider_result = "failure"
    else:
        provider_result = "unknown"
    return {
        "stage": entry.get("stage") if isinstance(entry.get("stage"), str) else "unknown",
        "provider": entry.get("provider") if isinstance(entry.get("provider"), str) else "unknown",
        "model": entry.get("model") if isinstance(entry.get("model"), str) else "unknown",
        "status": status if isinstance(status, str) else "unknown",
        "provider_result": provider_result,
        "stage_outcome": outcome if isinstance(outcome, str) else "unknown",
        "latency_ms": _number(entry.get("latency_ms")),
        "usage": usage,
        "retry_count": _integer(entry.get("retry_count")) or 0,
        "attempt_count": _integer(entry.get("attempt_count")),
        "attempt_id": entry.get("attempt_id") if isinstance(entry.get("attempt_id"), str) else None,
    }


def _calls_for_run(
    audits_json: str,
    default_provider: str,
    default_model: str,
) -> list[dict[str, Any]]:
    try:
        audits = json.loads(audits_json)
    except (TypeError, ValueError):
        return []
    if not isinstance(audits, list):
        return []
    # A run may persist a reservation and its completed replacement under the
    # same attempt_id. Keep one call, preferring the completed audit.
    by_attempt: dict[str, dict[str, Any]] = {}
    unkeyed: list[dict[str, Any]] = []
    for entry in audits:
        if not isinstance(entry, Mapping):
            continue
        call = _call_from_audit(entry)
        if call is None:
            continue
        if call["provider"] == "unknown":
            call["provider"] = default_provider
        if call["model"] == "unknown":
            call["model"] = default_model
        attempt_id = call["attempt_id"]
        if attempt_id is None:
            unkeyed.append(call)
        elif attempt_id not in by_attempt:
            by_attempt[attempt_id] = call
        else:
            previous = by_attempt[attempt_id]
            for key in ("latency_ms", "usage", "attempt_count"):
                if previous.get(key) is None and call.get(key) is not None:
                    previous[key] = call[key]
    return [*by_attempt.values(), *unkeyed]


def _known_sum(values: Iterable[int | None]) -> tuple[int | None, int, int]:
    items = list(values)
    known = [value for value in items if value is not None]
    return (sum(known) if known else None, len(known), len(items))


def _load_prices(path: str | None) -> dict[str, dict[str, dict[str, float]]] | None:
    if not path:
        return None
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise AnalysisError(f"Cannot read prices file: {path}") from error
    if not isinstance(payload, Mapping):
        raise AnalysisError("Prices file must be a JSON object keyed by provider.")
    result: dict[str, dict[str, dict[str, float]]] = {}
    for provider, models in payload.items():
        if not isinstance(provider, str) or not isinstance(models, Mapping):
            raise AnalysisError("Prices must map provider -> model -> prices object.")
        result[provider] = {}
        for model, prices in models.items():
            if not isinstance(model, str) or not isinstance(prices, Mapping):
                raise AnalysisError("Prices must map provider -> model -> prices object.")
            parsed: dict[str, float] = {}
            for key in (*_PRICE_KEYS, "cached_input_per_million"):
                value = prices.get(key)
                number = _number(value)
                if value is not None and number is None:
                    raise AnalysisError(f"Invalid price {provider}/{model}/{key}.")
                if number is not None:
                    parsed[key] = number
            if not all(key in parsed for key in _PRICE_KEYS):
                raise AnalysisError(f"Missing input/output price for {provider}/{model}.")
            result[provider][model] = parsed
    return result


def _call_cost(call: Mapping[str, Any], prices: Mapping[str, dict[str, dict[str, float]]] | None) -> float | None:
    if prices is None:
        return None
    usage = call.get("usage")
    if not isinstance(usage, Mapping):
        return None
    price = prices.get(str(call["provider"]), {}).get(str(call["model"]))
    if not price:
        return None
    input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("output_tokens")
    if input_tokens is None or output_tokens is None:
        return None
    cached = usage.get("cached_input_tokens")
    cached_price = price.get("cached_input_per_million")
    if cached is not None and cached_price is not None:
        input_cost = (input_tokens - cached) / 1_000_000 * price["input_per_million"]
        input_cost += cached / 1_000_000 * cached_price
    else:
        input_cost = input_tokens / 1_000_000 * price["input_per_million"]
    return input_cost + output_tokens / 1_000_000 * price["output_per_million"]


def _aggregate(calls: Sequence[Mapping[str, Any]], prices: Any) -> dict[str, Any]:
    latencies = [call["latency_ms"] for call in calls if call["latency_ms"] is not None]
    inputs = _known_sum(call["usage"].get("input_tokens") if call["usage"] else None for call in calls)
    outputs = _known_sum(call["usage"].get("output_tokens") if call["usage"] else None for call in calls)
    totals = _known_sum(call["usage"].get("total_tokens") if call["usage"] else None for call in calls)
    cached = _known_sum(call["usage"].get("cached_input_tokens") if call["usage"] else None for call in calls)
    costs = [_call_cost(call, prices) for call in calls]
    cost_known = [cost for cost in costs if cost is not None]
    return {
        "calls": len(calls),
        "provider_success": sum(call["provider_result"] == "success" for call in calls),
        "provider_failure": sum(call["provider_result"] == "failure" for call in calls),
        "provider_unknown": sum(call["provider_result"] == "unknown" for call in calls),
        "stage_success": sum(call["stage_outcome"] == "SUCCEEDED" for call in calls),
        "stage_failure": sum(call["stage_outcome"] == "FAILED" for call in calls),
        "retries": sum(call["retry_count"] for call in calls),
        "input_tokens": inputs[0],
        "input_tokens_known": f"{inputs[1]}/{inputs[2]}",
        "output_tokens": outputs[0],
        "output_tokens_known": f"{outputs[1]}/{outputs[2]}",
        "total_tokens": totals[0],
        "cached_input_tokens": cached[0],
        "cached_known": f"{cached[1]}/{cached[2]}",
        "latency_known": f"{len(latencies)}/{len(calls)}",
        "latency_sum_ms": round(sum(latencies), 3) if latencies else None,
        "latency_avg_ms": round(fmean(latencies), 3) if latencies else None,
        "cost": round(sum(cost_known), 6) if costs and len(cost_known) == len(costs) else None,
        "cost_status": (
            "UNAVAILABLE_NO_PRICES"
            if prices is None
            else "COMPLETE"
            if costs and len(cost_known) == len(costs)
            else "INCOMPLETE"
        ),
    }


def _parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def build_report(
    database: Path,
    *,
    run_id: str | None = None,
    since: str | None = None,
    prices: Mapping[str, dict[str, dict[str, float]]] | None = None,
) -> dict[str, Any]:
    connection = _connect_read_only(database)
    try:
        rows = _load_runs(connection, run_id=run_id, since=since)
    finally:
        connection.close()

    tasks: list[dict[str, Any]] = []
    all_calls: list[dict[str, Any]] = []
    for row in rows:
        calls = _calls_for_run(row["audit_json"], row["provider"], row["model"])
        for call in calls:
            call["run_id"] = row["run_id"]
        all_calls.extend(calls)
        created = _parse_timestamp(row["created_at"])
        updated = _parse_timestamp(row["updated_at"])
        span_ms = (
            round((updated - created).total_seconds() * 1000, 3)
            if created is not None and updated is not None and updated >= created
            else None
        )
        task_report = _aggregate(calls, prices)
        task_report.update(
            {
                "run_id": row["run_id"],
                "status": row["status"],
                "provider": row["provider"],
                "model": row["model"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "record_span_ms": span_ms,
            }
        )
        tasks.append(task_report)

    by_model: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    by_stage: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for call in all_calls:
        by_model[(call["provider"], call["model"])].append(call)
        by_stage[call["stage"]].append(call)

    models = [
        {"provider": provider, "model": model, **_aggregate(calls, prices)}
        for (provider, model), calls in sorted(by_model.items())
    ]
    stages = [
        {"stage": stage, **_aggregate(calls, prices)}
        for stage, calls in sorted(by_stage.items(), key=lambda item: (-sum(c["latency_ms"] or 0 for c in item[1]), item[0]))
    ]
    return {
        "schema_version": 1,
        "database": str(database),
        "runs": len(rows),
        "provider_calls": len(all_calls),
        "cached_usage_status": (
            "NO_CALLS"
            if not all_calls
            else "UNKNOWN"
            if any(call["usage"] and call["usage"].get("cached_input_tokens") is None for call in all_calls)
            or not any(call["usage"] for call in all_calls)
            else "REPORTED"
        ),
        "price_source": "PROVIDED" if prices is not None else "NOT_PROVIDED",
        "models": models,
        "stages": stages,
        "tasks": tasks,
    }


def _display(value: Any, *, suffix: str = "") -> str:
    if value is None:
        return "unknown"
    if isinstance(value, float):
        return f"{value:g}{suffix}"
    return f"{value}{suffix}"


def _duration(value: Any) -> str:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return "unknown"
    if value < 1000:
        return f"{value:.0f}ms"
    if value < 60_000:
        return f"{value / 1000:.1f}s"
    if value < 3_600_000:
        return f"{value / 60_000:.1f}m"
    return f"{value / 3_600_000:.1f}h"


def _token_sum(value: Any, known: str) -> str:
    if value is None:
        return "unknown"
    covered, total = known.split("/", 1)
    return f"{value}" + ("" if covered == total else "*")


def format_text(report: Mapping[str, Any]) -> str:
    lines = [
        f"Database: {report['database']}",
        f"Runs: {report['runs']}  Provider calls: {report['provider_calls']}  "
        f"Cached tokens: {report['cached_usage_status']}  Prices: {report['price_source']}",
        "",
        "Provider / model",
        "provider        model             calls  ok  fail  unk  retries  input  output  cached  avg_ms  total_ms  cost",
    ]
    for item in report["models"]:
        lines.append(
            f"{item['provider']:<15} {item['model']:<17} {item['calls']:>4}  "
            f"{item['provider_success']:>2}  {item['provider_failure']:>4}  {item['provider_unknown']:>3}  "
            f"{item['retries']:>7}  {_token_sum(item['input_tokens'], item['input_tokens_known']):>5}  "
            f"{_token_sum(item['output_tokens'], item['output_tokens_known']):>6}  "
            f"{_display(item['cached_input_tokens']):>6}  {_display(item['latency_avg_ms']):>6}  "
            f"{_display(item['latency_sum_ms']):>8}  {_display(item['cost'])}"
        )
    lines.extend(["", "Stages (sorted by model time)", "stage                     calls  input  output  avg_ms  total_ms  cost"])
    for item in report["stages"]:
        lines.append(
            f"{item['stage']:<25} {item['calls']:>5}  "
            f"{_token_sum(item['input_tokens'], item['input_tokens_known']):>5}  "
            f"{_token_sum(item['output_tokens'], item['output_tokens_known']):>6}  "
            f"{_display(item['latency_avg_ms']):>6}  {_display(item['latency_sum_ms']):>8}  {_display(item['cost'])}"
        )
    lines.extend(
        [
            "",
            "Tasks",
            "run        status   calls  model_ms  record_span  input  output  cost",
        ]
    )
    for item in report["tasks"]:
        lines.append(
            f"{item['run_id'][:8]:<8}  {item['status']:<7}  {item['calls']:>5}  "
            f"{_display(item['latency_sum_ms']):>8}  {_duration(item['record_span_ms']):>11}  "
            f"{_token_sum(item['input_tokens'], item['input_tokens_known']):>5}  "
            f"{_token_sum(item['output_tokens'], item['output_tokens_known']):>6}  {_display(item['cost'])}"
        )
    lines.extend(
        [
            "",
            "model_ms is the sum of known provider response latency; record_span is created_at->updated_at",
            "and may include human pauses, resumes or later draft edits. * marks a partial token sum: only",
            "some calls reported usage (see JSON *_known). Cached tokens are unknown when the provider/audit",
            "omits them and are never treated as zero. Cost is unavailable without a prices file or complete usage.",
        ]
    )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", type=Path, default=resolve_database_path())
    parser.add_argument("--run-id")
    parser.add_argument("--since", help="Only runs created on/after this YYYY-MM-DD date.")
    parser.add_argument("--prices", help="JSON prices: provider -> model -> input/output per million.")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)
    try:
        prices = _load_prices(args.prices)
        report = build_report(
            args.database,
            run_id=args.run_id,
            since=args.since,
            prices=prices,
        )
    except AnalysisError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.as_json else format_text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
