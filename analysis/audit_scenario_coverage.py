#!/usr/bin/env python3
"""Fail-closed scenario-coverage audit for the paired washout design simulation.

Cross-verifies the declared scenario set in ``washout_design_assumptions.json``
against the scenario names reported in a paired-design ``results.json``, then
emits descriptive per-scenario counts only: records, evaluable/unevaluable/missing
status accounting, and mandatory ``old_fraction`` isotope-readout presence.

Declared-versus-reported scenario-set mismatches (missing or extra), duplicate
scenario IDs, duplicate (system, replicate) pairs within one scenario/design, any
pooled or Wilson reporting key, and any dropped isotope readout all fail closed.
Correlated records and reused scenarios are not independent observations, so no
pooled-scenario statistic and no Wilson interval is ever produced.

This is a software reporting-invariant check, not scientific or clinical validation.
Developed by AI assistant; owner-reviewed before interpretation.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit_strata_reporting import (  # noqa: E402
    StrataAuditError,
    _is_forbidden_key,
    load_strict_json,
    sha256_file,
)

DEFAULT_ASSUMPTIONS = ROOT / "washout_design_assumptions.json"
DEFAULT_RESULTS = (
    ROOT / "washout-paired-design-simulation-run-2026-11-15" / "results.json"
)

AUDIT_SCHEMA = "iris-scenario-coverage-audit/1"
FIXTURE_SCHEMA = "iris-scenario-coverage-fixture/1"
RESULTS_SCHEMA_VERSION = "washout-paired-design-simulation/2"

ALLOWED_STATUSES = frozenset({"evaluable", "unevaluable", "missing"})
REQUIRED_READOUTS = ("total", "old_fraction", "compound")
ISOTOPE_READOUT_FIELD = "old_fraction"

COUNT_SEMANTICS = (
    "descriptive_per_scenario_only_no_pooling_no_wilson_no_confirmatory_claim"
)


class ScenarioCoverageAuditError(ValueError):
    """Raised when declared and reported scenario coverage or invariants disagree."""


def _rel_display(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _find_forbidden_keys(value: Any, root: str) -> list[str]:
    """Recursively collect forbidden pooled/Wilson reporting keys."""
    violations: list[str] = []

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for key, child in node.items():
                if isinstance(key, str) and _is_forbidden_key(key):
                    violations.append(f"{path}.{key}")
                walk(child, f"{path}.{key}")
        elif isinstance(node, list):
            for index, child in enumerate(node):
                walk(child, f"{path}[{index}]")

    walk(value, root)
    return violations


def _require_nonempty_str(value: Any, location: str) -> str:
    if not isinstance(value, str) or not value or value.strip() != value:
        raise ScenarioCoverageAuditError(
            f"{location} must be a non-empty string without leading or trailing whitespace"
        )
    return value


def _require_finite_number(value: Any, location: str) -> float:
    if type(value) not in (int, float):
        raise ScenarioCoverageAuditError(f"{location} must be a finite JSON number")
    return float(value)


def _validate_replicate(value: Any, location: str) -> int | str:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value and value.strip() == value:
        return value
    raise ScenarioCoverageAuditError(
        f"{location} must be a nonnegative integer or non-empty trimmed string"
    )


def _classify_status(status: Any, location: str) -> str:
    if status in ALLOWED_STATUSES:
        return status
    if isinstance(status, str) and status.startswith("not_evaluable"):
        return "unevaluable"
    raise ScenarioCoverageAuditError(
        f"{location} status {status!r} is unknown; allowed statuses are "
        f"{sorted(ALLOWED_STATUSES)} or a not_evaluable* variant"
    )


def _check_readout_flags(flags: Any, location: str) -> None:
    if not isinstance(flags, dict):
        raise ScenarioCoverageAuditError(f"{location}.readout_flags must be an object")
    if flags.get(ISOTOPE_READOUT_FIELD) is not True:
        raise ScenarioCoverageAuditError(
            f"{location} must retain the mandatory isotope old_fraction readout; "
            "dropping it makes old/new pools non-identifiable"
        )
    for readout in ("total", "compound"):
        if flags.get(readout) is not True:
            raise ScenarioCoverageAuditError(
                f"{location}.readout_flags must retain the {readout!r} readout"
            )


def _load_document(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise ScenarioCoverageAuditError(f"{label} file does not exist: {path}")
    try:
        return load_strict_json(path)
    except StrataAuditError as exc:
        raise ScenarioCoverageAuditError(f"cannot load {label}: {exc}") from exc


def _declared_scenarios(assumptions: dict[str, Any]) -> list[dict[str, Any]]:
    scenarios = assumptions.get("scenarios")
    if not isinstance(scenarios, list) or not scenarios:
        raise ScenarioCoverageAuditError("assumptions.scenarios must be a non-empty list")
    declared: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, entry in enumerate(scenarios):
        location = f"assumptions.scenarios[{index}]"
        if not isinstance(entry, dict):
            raise ScenarioCoverageAuditError(f"{location} must be an object")
        name = _require_nonempty_str(entry.get("name"), f"{location}.name")
        if name in seen:
            raise ScenarioCoverageAuditError(f"Duplicate declared scenario ID: {name!r}")
        seen.add(name)
        ratio = _require_finite_number(entry.get("half_time_ratio"), f"{location}.half_time_ratio")
        declared.append({"name": name, "half_time_ratio": ratio})
    return declared


def _reported_scenarios(results: dict[str, Any]) -> list[dict[str, Any]]:
    if results.get("schema_version") != RESULTS_SCHEMA_VERSION:
        raise ScenarioCoverageAuditError(
            f"results.schema_version must be {RESULTS_SCHEMA_VERSION!r}"
        )
    if results.get("data_kind") != "synthetic":
        raise ScenarioCoverageAuditError("results.data_kind must be 'synthetic'")
    scenarios = results.get("scenarios")
    if not isinstance(scenarios, list) or not scenarios:
        raise ScenarioCoverageAuditError("results.scenarios must be a non-empty list")
    reported: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, entry in enumerate(scenarios):
        location = f"results.scenarios[{index}]"
        if not isinstance(entry, dict):
            raise ScenarioCoverageAuditError(f"{location} must be an object")
        name = _require_nonempty_str(entry.get("name"), f"{location}.name")
        if name in seen:
            raise ScenarioCoverageAuditError(f"Duplicate reported scenario ID: {name!r}")
        seen.add(name)
        ratio = _require_finite_number(entry.get("half_time_ratio"), f"{location}.half_time_ratio")
        designs = entry.get("designs")
        if not isinstance(designs, dict) or not designs:
            raise ScenarioCoverageAuditError(f"{location}.designs must be a non-empty object")
        reported.append({"name": name, "half_time_ratio": ratio, "designs": designs})
    return reported


def _declared_pairs_by_design(assumptions: dict[str, Any]) -> dict[str, set[tuple[str, int]]]:
    designs = assumptions.get("designs")
    if not isinstance(designs, dict) or not designs:
        raise ScenarioCoverageAuditError("assumptions.designs must be a non-empty object")
    declared_pairs: dict[str, set[tuple[str, int]]] = {}
    for design_name, spec in designs.items():
        location = f"assumptions.designs.{design_name}"
        if not isinstance(design_name, str) or not design_name:
            raise ScenarioCoverageAuditError("assumptions.designs keys must be non-empty strings")
        if not isinstance(spec, dict):
            raise ScenarioCoverageAuditError(f"{location} must be an object")
        systems = spec.get("systems")
        if (
            not isinstance(systems, list)
            or not systems
            or any(
                not isinstance(system, str) or not system or system.strip() != system
                for system in systems
            )
            or len(set(systems)) != len(systems)
        ):
            raise ScenarioCoverageAuditError(
                f"{location}.systems must be a non-empty list of unique trimmed strings"
            )
        replicates = spec.get("replicates")
        if type(replicates) is not int or replicates < 1:
            raise ScenarioCoverageAuditError(
                f"{location}.replicates must be a positive integer count"
            )
        declared_pairs[design_name] = {
            (system, replicate) for system in systems for replicate in range(replicates)
        }
    return declared_pairs


def _audit_design_records(
    records: Any,
    location: str,
    declared_pairs: set[tuple[str, int]] | None,
) -> dict[str, Any]:
    if not isinstance(records, list):
        raise ScenarioCoverageAuditError(f"{location}.records must be a list")
    record_status_counts = {status: 0 for status in sorted(ALLOWED_STATUSES)}
    arm_status_counts = {status: 0 for status in sorted(ALLOWED_STATUSES)}
    seen_pairs: set[tuple[str, int | str]] = set()
    readouts_checked = 0

    for index, record in enumerate(records):
        rloc = f"{location}.records[{index}]"
        if not isinstance(record, dict):
            raise ScenarioCoverageAuditError(f"{rloc} must be an object")
        system = _require_nonempty_str(record.get("system"), f"{rloc}.system")
        replicate = _validate_replicate(record.get("replicate"), f"{rloc}.replicate")
        pair = (system, replicate)
        if pair in seen_pairs:
            raise ScenarioCoverageAuditError(
                f"{location}: duplicate (system, replicate) pair {pair!r} "
                "within one scenario/design"
            )
        seen_pairs.add(pair)

        decision = record.get("decision")
        if decision is None:
            record_status_counts["missing"] += 1
        elif not isinstance(decision, dict):
            raise ScenarioCoverageAuditError(f"{rloc}.decision must be an object or null")
        elif decision.get("status") is None:
            record_status_counts["missing"] += 1
        else:
            record_status_counts[_classify_status(decision["status"], f"{rloc}.decision")] += 1

        arms = record.get("arms")
        if not isinstance(arms, dict) or not arms:
            raise ScenarioCoverageAuditError(f"{rloc}.arms must be a non-empty object")
        for arm_name, arm in arms.items():
            aloc = f"{rloc}.arms.{arm_name}"
            if not isinstance(arm, dict):
                raise ScenarioCoverageAuditError(f"{aloc} must be an object")
            status = arm.get("status")
            bucket = "missing" if status is None else _classify_status(status, aloc)
            flags = arm.get("readout_flags")
            if flags is None:
                if bucket == "evaluable":
                    raise ScenarioCoverageAuditError(
                        f"{aloc}: evaluable arm fit must retain readout flags "
                        "including the mandatory old_fraction readout"
                    )
            else:
                _check_readout_flags(flags, aloc)
                readouts_checked += 1
            arm_status_counts[bucket] += 1

    observed_records = len(records)
    row: dict[str, Any] = {
        "observed_records": observed_records,
        "record_status_counts": {
            **record_status_counts,
            "total_records": observed_records,
        },
        "arm_status_counts": {
            **arm_status_counts,
            "total_arm_records": sum(arm_status_counts.values()),
        },
        "readouts_checked": readouts_checked,
        "old_fraction_present_in_every_readout": True,
    }
    if declared_pairs is not None:
        row["declared_expected_pairs"] = len(declared_pairs)
        row["declared_pairs_without_records"] = len(declared_pairs - seen_pairs)
        row["records_outside_declared_design"] = len(seen_pairs - declared_pairs)
    else:
        row["declared_expected_pairs"] = None
        row["declared_pairs_without_records"] = None
        row["records_outside_declared_design"] = None
    return row


def audit_scenario_coverage(
    assumptions: dict[str, Any],
    results: dict[str, Any],
    *,
    inputs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Cross-verify declared scenario coverage against reported results and count.

    Fails closed on scenario-set mismatch (missing or extra), duplicate scenario
    IDs, duplicate (system, replicate) pairs within one scenario/design, forbidden
    pooled/Wilson keys, unknown statuses, and any dropped old_fraction readout.
    All emitted counts are descriptive and strictly within one scenario (and design);
    nothing is pooled across scenarios and no Wilson interval is produced.
    """
    if not isinstance(assumptions, dict) or not isinstance(results, dict):
        raise ScenarioCoverageAuditError("Assumptions and results must be JSON objects.")

    for document, root in ((assumptions, "assumptions"), (results, "results")):
        forbidden = _find_forbidden_keys(document, root)
        if forbidden:
            raise ScenarioCoverageAuditError(
                "Forbidden pooled or inferential reporting fields present: "
                + ", ".join(sorted(forbidden))
            )

    declared = _declared_scenarios(assumptions)
    reported = _reported_scenarios(results)
    declared_pairs_by_design = _declared_pairs_by_design(assumptions)

    declared_names = [row["name"] for row in declared]
    reported_names = [row["name"] for row in reported]
    declared_set = set(declared_names)
    reported_set = set(reported_names)
    missing = [name for name in declared_names if name not in reported_set]
    extra = [name for name in reported_names if name not in declared_set]
    if missing or extra:
        parts = []
        if missing:
            parts.append(f"declared scenario(s) missing from results: {missing}")
        if extra:
            parts.append(f"reported scenario(s) not declared in assumptions: {extra}")
        raise ScenarioCoverageAuditError(
            "Declared and reported scenario ID sets differ: " + "; ".join(parts)
        )

    declared_by_name = {row["name"]: row for row in declared}
    for row in reported:
        declared_row = declared_by_name[row["name"]]
        if declared_row["half_time_ratio"] != row["half_time_ratio"]:
            raise ScenarioCoverageAuditError(
                f"Scenario {row['name']!r} declared half_time_ratio "
                f"{declared_row['half_time_ratio']!r} differs from reported "
                f"{row['half_time_ratio']!r}"
            )

    scenario_rows: list[dict[str, Any]] = []
    for row in reported:
        scenario_id = row["name"]
        declared_row = declared_by_name[scenario_id]
        reported_designs = row["designs"]
        undeclared_designs = sorted(
            name for name in reported_designs if name not in declared_pairs_by_design
        )
        design_rows: dict[str, Any] = {}
        for design_name in sorted(set(declared_pairs_by_design) | set(reported_designs)):
            location = f"results.scenarios[{scenario_id!r}].designs.{design_name}"
            declared_pairs = declared_pairs_by_design.get(design_name)
            if design_name in reported_designs:
                design_output = reported_designs[design_name]
                if not isinstance(design_output, dict):
                    raise ScenarioCoverageAuditError(f"{location} must be an object")
                records = design_output.get("records", [])
            else:
                records = []
            design_rows[design_name] = _audit_design_records(
                records, location, declared_pairs
            )

        total_observed = sum(
            design_row["observed_records"] for design_row in design_rows.values()
        )
        total_record_status = {
            status: sum(
                design_row["record_status_counts"][status]
                for design_row in design_rows.values()
            )
            for status in sorted(ALLOWED_STATUSES)
        }
        total_arm_status = {
            status: sum(
                design_row["arm_status_counts"][status]
                for design_row in design_rows.values()
            )
            for status in sorted(ALLOWED_STATUSES)
        }
        scenario_rows.append({
            "scenario_id": scenario_id,
            "declared_half_time_ratio": declared_row["half_time_ratio"],
            "reported_half_time_ratio": row["half_time_ratio"],
            "undeclared_designs": undeclared_designs,
            "designs": design_rows,
            "total_observed_records": total_observed,
            "total_record_status_counts": {
                **total_record_status,
                "total_records": total_observed,
            },
            "total_arm_status_counts": {
                **total_arm_status,
                "total_arm_records": sum(total_arm_status.values()),
            },
            "total_readouts_checked": sum(
                design_row["readouts_checked"] for design_row in design_rows.values()
            ),
            "old_fraction_present_in_every_readout": True,
            "count_semantics": COUNT_SEMANTICS,
        })

    audit: dict[str, Any] = {
        "schema": AUDIT_SCHEMA,
        "descriptive_per_scenario_only": True,
        "pooled_statistics_allowed": False,
        "confirmatory_claim_allowed": False,
        "synthetic_only": True,
        "scenario_set_match": True,
        "declared_scenario_count": len(declared_names),
        "reported_scenario_count": len(reported_names),
        "declared_scenarios": declared_names,
        "reported_scenarios": reported_names,
        "per_scenario_counts": scenario_rows,
        "total_observed_records": sum(
            scenario_row["total_observed_records"] for scenario_row in scenario_rows
        ),
        "total_arm_records": sum(
            scenario_row["total_arm_status_counts"]["total_arm_records"]
            for scenario_row in scenario_rows
        ),
        "old_fraction_readouts_checked": sum(
            scenario_row["total_readouts_checked"] for scenario_row in scenario_rows
        ),
        "isotope_readout_field": ISOTOPE_READOUT_FIELD,
        "inputs": inputs if inputs is not None else {"mode": "in_memory"},
        "interpretation": (
            "Descriptive per-scenario coverage counts only. Declared scenarios must "
            "match reported scenario names exactly; counts stay within one scenario "
            "and design. Correlated records and reused scenarios are not independent "
            "observations, so no pooled-scenario statistic, Wilson interval, or "
            "confirmatory claim is produced. The isotope old_fraction readout must "
            "remain in every fitted arm."
        ),
        "scientific_review": "not_established_by_this_tool",
    }

    if _find_forbidden_keys(audit["per_scenario_counts"], "audit.per_scenario_counts"):
        raise ScenarioCoverageAuditError(
            "Internal invariant failure: forbidden key in audit output"
        )
    return audit


def audit_scenario_coverage_files(
    assumptions_path: Path = DEFAULT_ASSUMPTIONS,
    results_path: Path = DEFAULT_RESULTS,
) -> dict[str, Any]:
    """Read, hash, and audit the declared assumptions and reported results files."""
    assumptions_path = Path(assumptions_path)
    results_path = Path(results_path)
    assumptions_sha256 = sha256_file(assumptions_path) if assumptions_path.is_file() else None
    assumptions = _load_document(assumptions_path, "assumptions")
    results_sha256 = sha256_file(results_path) if results_path.is_file() else None
    results = _load_document(results_path, "results")
    return audit_scenario_coverage(
        assumptions,
        results,
        inputs={
            "mode": "files",
            "assumptions_path": _rel_display(assumptions_path),
            "assumptions_sha256": assumptions_sha256,
            "results_path": _rel_display(results_path),
            "results_sha256": results_sha256,
        },
    )


def audit_scenario_coverage_fixture(fixture_path: Path) -> dict[str, Any]:
    """Audit a synthetic fixture that embeds both an assumptions and a results document."""
    fixture_path = Path(fixture_path)
    fixture = _load_document(fixture_path, "fixture")
    if fixture.get("schema") != FIXTURE_SCHEMA:
        raise ScenarioCoverageAuditError(f"fixture.schema must be {FIXTURE_SCHEMA!r}")
    assumptions = fixture.get("assumptions")
    results = fixture.get("results")
    if not isinstance(assumptions, dict):
        raise ScenarioCoverageAuditError("fixture.assumptions must be a JSON object")
    if not isinstance(results, dict):
        raise ScenarioCoverageAuditError("fixture.results must be a JSON object")
    return audit_scenario_coverage(
        assumptions,
        results,
        inputs={
            "mode": "fixture",
            "fixture_path": _rel_display(fixture_path),
            "fixture_sha256": sha256_file(fixture_path),
        },
    )


def serialize_audit(audit: dict[str, Any]) -> str:
    return json.dumps(audit, indent=2, sort_keys=True, allow_nan=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--assumptions",
        type=Path,
        default=None,
        help=(
            "Path to the declared washout design assumptions JSON "
            "(default: analysis/washout_design_assumptions.json)"
        ),
    )
    parser.add_argument(
        "--results",
        type=Path,
        default=None,
        help=(
            "Path to the paired-design results JSON (default: the pinned "
            "washout-paired-design-simulation-run-2026-11-15/results.json)"
        ),
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=None,
        help=(
            "Path to a synthetic coverage fixture embedding both documents; "
            "cannot be combined with --assumptions or --results"
        ),
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output path for the JSON audit (stdout when omitted)",
    )
    args = parser.parse_args(argv)

    if args.fixture is not None:
        if args.assumptions is not None or args.results is not None:
            parser.error("--fixture cannot be combined with --assumptions or --results")
        try:
            audit = audit_scenario_coverage_fixture(args.fixture)
        except (ScenarioCoverageAuditError, OSError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    else:
        assumptions_path = args.assumptions or DEFAULT_ASSUMPTIONS
        results_path = args.results or DEFAULT_RESULTS
        try:
            audit = audit_scenario_coverage_files(assumptions_path, results_path)
        except (ScenarioCoverageAuditError, OSError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    payload = serialize_audit(audit)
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
