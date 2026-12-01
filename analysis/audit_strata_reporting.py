#!/usr/bin/env python3
"""Fail-closed auditor for missing, unevaluable, and evaluable reporting strata.

Validates a synthetic strata reporting fixture against project statistical-independence
and mandatory isotope-readout invariants, then emits a descriptive per-scenario count
table with per-status entries (evaluable / unevaluable / missing) without pooled-scenario
aggregates or Wilson intervals.

This is a software reporting-invariant check, not scientific or clinical validation.
Developed by AI assistant; owner-reviewed before interpretation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
DEFAULT_FIXTURE = ROOT / "strata-reporting-fixture.json"

FIXTURE_SCHEMA = "iris-strata-reporting-fixture/1"
AUDIT_SCHEMA = "iris-strata-reporting-audit/1"

ALLOWED_STATUSES = frozenset({"evaluable", "unevaluable", "missing"})
REQUIRED_READOUTS = ("total", "old_fraction", "compound")

FORBIDDEN_REPORTING_KEYS = frozenset({
    "wilson",
    "wilson_interval",
    "wilson_95_interval",
    "wilson_score",
    "wilson_ci",
    "pooled",
    "pooled_summary",
    "pooled_scenario",
    "pooled_statistics",
    "scenario_pooled",
    "scenario_aggregate",
    "cross_scenario_summary",
    "matched_aggregate",
})


class StrataAuditError(ValueError):
    """Raised when a strata fixture violates reporting or identifiability invariants."""


def sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _is_forbidden_key(key: str) -> bool:
    lowered = key.lower()
    return (
        lowered in FORBIDDEN_REPORTING_KEYS
        or lowered == "pooled"
        or lowered.startswith("pooled_")
        or "_pooled" in lowered
        or lowered.startswith("matched_aggregate")
        or lowered.startswith("wilson")
        or "wilson_" in lowered
        or "_wilson" in lowered
    )


def _find_forbidden_keys(value: Any, path: str = "fixture") -> list[str]:
    violations: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(key, str) and _is_forbidden_key(key):
                violations.append(f"{path}.{key}")
            violations.extend(_find_forbidden_keys(child, f"{path}.{key}"))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            violations.extend(_find_forbidden_keys(child, f"{path}[{index}]"))
    return violations


def _reject_nonfinite(value: Any, path: str = "fixture") -> None:
    if type(value) is float and not math.isfinite(value):
        raise StrataAuditError(f"{path} contains a non-finite number")
    if isinstance(value, dict):
        for key, child in value.items():
            _reject_nonfinite(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _reject_nonfinite(child, f"{path}[{index}]")


def load_strict_json(path: Path) -> dict[str, Any]:
    """Load JSON strictly, rejecting duplicate keys and non-finite constants."""
    def no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise StrataAuditError(f"{path}: duplicate JSON key {key!r}")
            result[key] = value
        return result

    def no_nonfinite_constant(constant: str) -> Any:
        raise StrataAuditError(f"{path}: non-finite JSON constant {constant!r} is not allowed")

    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(
            raw,
            object_pairs_hook=no_duplicate_keys,
            parse_constant=no_nonfinite_constant,
        )
    except StrataAuditError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise StrataAuditError(f"cannot load valid JSON from {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise StrataAuditError(f"{path}: top-level JSON value must be an object")
    _reject_nonfinite(data, str(path))
    return data


def _require_nonempty_str(value: Any, location: str) -> str:
    if not isinstance(value, str) or not value or value.strip() != value:
        raise StrataAuditError(
            f"{location} must be a non-empty string without leading or trailing whitespace"
        )
    return value


def _validate_replicate(value: Any, location: str) -> int | str:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value and value.strip() == value:
        return value
    raise StrataAuditError(
        f"{location} must be a nonnegative integer or non-empty trimmed string"
    )


def _validate_readouts(readouts: Any, status: str, location: str) -> None:
    if not isinstance(readouts, dict) or set(readouts) != set(REQUIRED_READOUTS):
        raise StrataAuditError(
            f"{location}.readouts must declare exact keys {list(REQUIRED_READOUTS)}"
        )
    for key in REQUIRED_READOUTS:
        if type(readouts[key]) is not bool:
            raise StrataAuditError(f"{location}.readouts.{key} must be a JSON boolean")
    if status == "evaluable":
        if not all(readouts[key] is True for key in REQUIRED_READOUTS):
            raise StrataAuditError(
                f"{location}: evaluable record must retain all mandatory readouts "
                "(total, old_fraction, compound)"
            )
    elif status == "unevaluable":
        if readouts["old_fraction"] is not True:
            raise StrataAuditError(
                f"{location}: unevaluable record must not drop the mandatory old_fraction isotope readout"
            )
    elif status == "missing":
        if any(readouts[key] is True for key in REQUIRED_READOUTS):
            raise StrataAuditError(
                f"{location}: missing record cannot claim collected readout values"
            )


def _validate_concentration_ladder(ladder: Any) -> None:
    if not isinstance(ladder, dict):
        raise StrataAuditError("fixture.concentration_ladder_reference must be an object")
    if ladder.get("compound") != "TPC2-A1-P":
        raise StrataAuditError("concentration_ladder_reference.compound must be 'TPC2-A1-P'")
    rng = ladder.get("range_uM")
    if (
        not isinstance(rng, list)
        or len(rng) != 2
        or any(type(v) not in (int, float) or not math.isfinite(v) for v in rng)
        or float(rng[0]) != 1.05
        or float(rng[1]) != 105.0
    ):
        raise StrataAuditError(
            "concentration_ladder_reference.range_uM must be [1.05, 105.0]"
        )
    if ladder.get("anchor_ec50_uM") != 10.5 or ladder.get("anchor_ec50_sd_uM") != 1.9:
        raise StrataAuditError(
            "concentration_ladder_reference must preserve 10.5 +/- 1.9 uM EC50 anchor"
        )
    _require_nonempty_str(
        ladder.get("upper_end_status"),
        "concentration_ladder_reference.upper_end_status",
    )


def audit_strata_fixture(
    fixture: dict[str, Any],
    *,
    fixture_sha256: str | None = None,
    fixture_path: str | None = None,
    allow_pooled: bool = False,
    allow_wilson: bool = False,
) -> dict[str, Any]:
    """Validate a strata reporting fixture and build a descriptive per-scenario audit.

    Fails closed if pooled or Wilson statistics are requested or present in the input,
    if the mandatory old_fraction isotope readout is absent, if any unknown status
    appears, or if an unevaluable record omits its exclusion_reason.
    """
    if allow_pooled or allow_wilson:
        raise StrataAuditError(
            "Pooled-scenario aggregates and Wilson intervals are strictly forbidden; "
            "correlated records and reused scenarios are not independent observations."
        )
    if not isinstance(fixture, dict):
        raise StrataAuditError("Fixture must be a JSON object.")

    _reject_nonfinite(fixture, "fixture")

    forbidden = _find_forbidden_keys(fixture, "fixture")
    if forbidden:
        raise StrataAuditError(
            "Forbidden pooled or inferential reporting fields present: "
            + ", ".join(sorted(forbidden))
        )

    if fixture.get("schema") != FIXTURE_SCHEMA:
        raise StrataAuditError(f"fixture.schema must be {FIXTURE_SCHEMA!r}")
    if fixture.get("synthetic") is not True:
        raise StrataAuditError("fixture.synthetic must be JSON true")
    if fixture.get("data_kind") != "synthetic":
        raise StrataAuditError("fixture.data_kind must be 'synthetic'")
    if fixture.get("isotope_readout_present") is not True:
        raise StrataAuditError(
            "Mandatory isotope readout ('old_fraction') cannot be dropped "
            "(~200x non-identifiability loss); fixture.isotope_readout_present must be true."
        )
    if fixture.get("isotope_readout_field") != "old_fraction":
        raise StrataAuditError("fixture.isotope_readout_field must be 'old_fraction'")

    if "concentration_ladder_reference" in fixture:
        _validate_concentration_ladder(fixture["concentration_ladder_reference"])

    scenarios = fixture.get("scenarios")
    if not isinstance(scenarios, list) or not scenarios:
        raise StrataAuditError("fixture.scenarios must be a non-empty list")

    seen_scenarios: set[str] = set()
    scenario_rows: list[dict[str, Any]] = []

    for s_idx, scenario in enumerate(scenarios):
        sloc = f"fixture.scenarios[{s_idx}]"
        if not isinstance(scenario, dict):
            raise StrataAuditError(f"{sloc} must be an object")
        scenario_id = _require_nonempty_str(scenario.get("scenario_id"), f"{sloc}.scenario_id")
        if scenario_id in seen_scenarios:
            raise StrataAuditError(f"Duplicate scenario_id: {scenario_id!r}")
        seen_scenarios.add(scenario_id)

        compound_arm = _require_nonempty_str(scenario.get("compound_arm"), f"{sloc}.compound_arm")
        records = scenario.get("records")
        if not isinstance(records, list) or not records:
            raise StrataAuditError(f"{sloc}.records must be a non-empty list")

        counts = {"evaluable": 0, "unevaluable": 0, "missing": 0}
        by_system: dict[str, dict[str, int]] = {}
        exclusion_reasons: dict[str, int] = {}
        missing_reasons: dict[str, int] = {}
        status_entries: dict[str, list[dict[str, Any]]] = {
            "evaluable": [], "unevaluable": [], "missing": [],
        }
        seen_record_ids: set[str] = set()
        seen_pairs: set[tuple[str, int | str]] = set()

        for r_idx, record in enumerate(records):
            rloc = f"{sloc}.records[{r_idx}]"
            if not isinstance(record, dict):
                raise StrataAuditError(f"{rloc} must be an object")
            record_id = _require_nonempty_str(record.get("record_id"), f"{rloc}.record_id")
            if record_id in seen_record_ids:
                raise StrataAuditError(f"{sloc}: duplicate record_id {record_id!r}")
            seen_record_ids.add(record_id)

            system = _require_nonempty_str(record.get("system"), f"{rloc}.system")
            replicate = _validate_replicate(record.get("replicate"), f"{rloc}.replicate")
            pair_key = (system, replicate)
            if pair_key in seen_pairs:
                raise StrataAuditError(
                    f"{sloc}: duplicate (system, replicate) pair {pair_key!r}"
                )
            seen_pairs.add(pair_key)

            status = record.get("status")
            if not isinstance(status, str) or status not in ALLOWED_STATUSES:
                raise StrataAuditError(
                    f"{rloc}.status {status!r} is unknown; "
                    f"allowed statuses are {sorted(ALLOWED_STATUSES)}"
                )

            if type(record.get("paired_exposure_complete")) is not bool:
                raise StrataAuditError(f"{rloc}.paired_exposure_complete must be a JSON boolean")
            if type(record.get("withdrawal_complete")) is not bool:
                raise StrataAuditError(f"{rloc}.withdrawal_complete must be a JSON boolean")

            _validate_readouts(record.get("readouts"), status, rloc)

            if "concentration_uM" in record:
                conc = record["concentration_uM"]
                if type(conc) not in (int, float) or not math.isfinite(conc) or conc <= 0:
                    raise StrataAuditError(
                        f"{rloc}.concentration_uM must be a finite positive number"
                    )
                if compound_arm == "TPC2-A1-P_synthetic" and not (1.05 <= float(conc) <= 105.0):
                    raise StrataAuditError(
                        f"{rloc}.concentration_uM={conc} falls outside the declared "
                        "TPC2-A1-P ladder [1.05, 105.0] uM"
                    )

            exclusion_reason = record.get("exclusion_reason")
            if status == "unevaluable":
                reason = _require_nonempty_str(exclusion_reason, f"{rloc}.exclusion_reason")
                exclusion_reasons[reason] = exclusion_reasons.get(reason, 0) + 1
            elif status == "evaluable":
                if record["paired_exposure_complete"] is not True or record["withdrawal_complete"] is not True:
                    raise StrataAuditError(
                        f"{rloc}: evaluable record requires both paired_exposure_complete=true "
                        "and withdrawal_complete=true"
                    )
                if exclusion_reason is not None:
                    raise StrataAuditError(
                        f"{rloc}: evaluable record must have exclusion_reason=null"
                    )
            else:  # status == "missing"
                if record["paired_exposure_complete"] is not False or record["withdrawal_complete"] is not False:
                    raise StrataAuditError(
                        f"{rloc}: missing record cannot mark exposure or withdrawal complete"
                    )
                if exclusion_reason is not None:
                    raise StrataAuditError(
                        f"{rloc}: missing record must keep exclusion_reason=null (use missing_reason)"
                    )
                if "missing_reason" in record and record["missing_reason"] is not None:
                    m_reason = _require_nonempty_str(
                        record["missing_reason"], f"{rloc}.missing_reason"
                    )
                    missing_reasons[m_reason] = missing_reasons.get(m_reason, 0) + 1

            entry: dict[str, Any] = {
                "record_id": record_id,
                "system": system,
                "replicate": replicate,
            }
            if status == "unevaluable":
                entry["exclusion_reason"] = record.get("exclusion_reason")
                entry["old_fraction_retained"] = True
            elif status == "missing":
                entry["missing_reason"] = record.get("missing_reason")
            status_entries[status].append(entry)

            counts[status] += 1
            sys_counts = by_system.setdefault(
                system, {"evaluable": 0, "unevaluable": 0, "missing": 0, "total_strata_records": 0}
            )
            sys_counts[status] += 1
            sys_counts["total_strata_records"] += 1

        ordered_systems = {sys_name: by_system[sys_name] for sys_name in sorted(by_system)}
        scenario_rows.append({
            "scenario_id": scenario_id,
            "compound_arm": compound_arm,
            "counts": {
                "evaluable": counts["evaluable"],
                "unevaluable": counts["unevaluable"],
                "missing": counts["missing"],
                "total_strata_records": sum(counts.values()),
            },
            "unevaluable_exclusion_reasons": dict(sorted(exclusion_reasons.items())),
            "missing_reasons": dict(sorted(missing_reasons.items())),
            "status_entries": status_entries,
            "by_system": ordered_systems,
            "count_semantics": (
                "descriptive_within_single_scenario_only_missing_not_coerced_to_zero_"
                "no_scenario_pooling_no_wilson_intervals"
            ),
        })

    audit: dict[str, Any] = {
        "schema": AUDIT_SCHEMA,
        "source_fixture_schema": FIXTURE_SCHEMA,
        "synthetic": True,
        "pooled_statistics_reported": False,
        "wilson_intervals_reported": False,
        "isotope_readout_retained": True,
        "isotope_readout_field": "old_fraction",
        "scenario_count": len(scenario_rows),
        "per_scenario_counts": scenario_rows,
        "interpretation": (
            "Descriptive per-scenario strata counts and per-status entries only. "
            "Evaluable, unevaluable and missing strata stay distinct: an unevaluable "
            "entry keeps its exclusion_reason and the mandatory old_fraction isotope "
            "readout, and a missing stratum remains explicitly uncollected and is never "
            "coerced to zero or pooled. Correlated records and reused scenarios are not "
            "independent observations; no pooled-scenario inference or Wilson intervals "
            "are produced."
        ),
        "scientific_review": "not_established_by_this_tool",
    }
    if fixture_path is not None:
        audit["fixture_path"] = fixture_path
    if fixture_sha256 is not None:
        audit["fixture_sha256"] = fixture_sha256

    if _find_forbidden_keys(audit["per_scenario_counts"], "audit.per_scenario_counts"):
        raise StrataAuditError("Internal invariant failure: forbidden key in audit output")
    return audit


def audit_strata_file(
    path: Path,
    *,
    allow_pooled: bool = False,
    allow_wilson: bool = False,
) -> dict[str, Any]:
    """Read, hash, validate, and audit a strata reporting fixture file."""
    if not path.is_file():
        raise StrataAuditError(f"Strata fixture file does not exist: {path}")
    file_hash = sha256_file(path)
    fixture = load_strict_json(path)
    rel_display = path.as_posix()
    repo_root = ROOT.parent
    try:
        rel_display = path.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        pass
    return audit_strata_fixture(
        fixture,
        fixture_sha256=file_hash,
        fixture_path=rel_display,
        allow_pooled=allow_pooled,
        allow_wilson=allow_wilson,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fixture",
        type=Path,
        default=DEFAULT_FIXTURE,
        help="Path to strata reporting fixture JSON (default: analysis/strata-reporting-fixture.json)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output path to write the JSON audit (prints to stdout when omitted)",
    )
    parser.add_argument(
        "--pool-scenarios",
        action="store_true",
        help="Forbidden option: requesting pooled-scenario statistics fails closed.",
    )
    parser.add_argument(
        "--wilson-intervals",
        action="store_true",
        help="Forbidden option: requesting Wilson intervals fails closed.",
    )
    args = parser.parse_args(argv)

    try:
        result = audit_strata_file(
            args.fixture,
            allow_pooled=args.pool_scenarios,
            allow_wilson=args.wilson_intervals,
        )
    except (StrataAuditError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    payload = json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if args.out is not None:
        if args.out.exists():
            print(f"error: output path already exists: {args.out}", file=sys.stderr)
            return 2
        args.out.write_text(payload, encoding="utf-8")
    else:
        sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
