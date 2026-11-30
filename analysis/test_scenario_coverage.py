#!/usr/bin/env python3
"""Unit and CLI regression tests for the scenario-coverage audit.

All fixture data are synthetic. These tests verify declared-versus-reported
scenario coverage, fail-closed rejection paths, deterministic serialization, and
read-only preservation of pinned artifacts—not scientific or clinical validity.
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit_scenario_coverage import (  # noqa: E402
    AUDIT_SCHEMA,
    DEFAULT_ASSUMPTIONS,
    DEFAULT_RESULTS,
    FIXTURE_SCHEMA,
    ScenarioCoverageAuditError,
    audit_scenario_coverage,
    audit_scenario_coverage_files,
    audit_scenario_coverage_fixture,
    serialize_audit,
    sha256_file,
)
from audit_strata_reporting import _is_forbidden_key, load_strict_json  # noqa: E402

EXPECTED_ASSUMPTIONS_SHA256 = (
    "c16af9c21afaea313eb5bead6d229f67eb7c3e42b98c1e69378d19c81dc9ef3f"
)
EXPECTED_RESULTS_SHA256 = (
    "15b93eb9598093d710c57f0074604968c39dd5fecc1f778e75523a8d2ad3a11d"
)
EXPECTED_SCENARIOS = ["ratio_1_00", "ratio_1_25", "ratio_1_50", "ratio_2_00"]
SCRIPT = ROOT / "audit_scenario_coverage.py"


def load_real_documents() -> tuple[dict, dict]:
    return load_strict_json(DEFAULT_ASSUMPTIONS), load_strict_json(DEFAULT_RESULTS)


def write_fixture(directory: str, assumptions: dict, results: dict) -> Path:
    path = Path(directory) / "scenario-coverage-fixture.json"
    payload = {
        "schema": FIXTURE_SCHEMA,
        "assumptions": assumptions,
        "results": results,
    }
    path.write_text(
        json.dumps(payload, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return path


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(REPO_ROOT),
    )


class ScenarioCoverageAuditTests(unittest.TestCase):
    def test_real_pinned_files_pass_with_exact_counts_and_pins(self):
        before = (sha256_file(DEFAULT_ASSUMPTIONS), sha256_file(DEFAULT_RESULTS))
        audit = audit_scenario_coverage_files(DEFAULT_ASSUMPTIONS, DEFAULT_RESULTS)
        after = (sha256_file(DEFAULT_ASSUMPTIONS), sha256_file(DEFAULT_RESULTS))
        self.assertEqual(before, after)
        self.assertEqual(before[0], EXPECTED_ASSUMPTIONS_SHA256)
        self.assertEqual(before[1], EXPECTED_RESULTS_SHA256)

        self.assertEqual(audit["schema"], AUDIT_SCHEMA)
        self.assertIs(audit["descriptive_per_scenario_only"], True)
        self.assertIs(audit["pooled_statistics_allowed"], False)
        self.assertIs(audit["confirmatory_claim_allowed"], False)
        self.assertIs(audit["synthetic_only"], True)
        self.assertIs(audit["scenario_set_match"], True)
        self.assertEqual(audit["isotope_readout_field"], "old_fraction")
        self.assertEqual(audit["scientific_review"], "not_established_by_this_tool")

        self.assertEqual(audit["inputs"]["mode"], "files")
        self.assertEqual(
            audit["inputs"]["assumptions_sha256"], EXPECTED_ASSUMPTIONS_SHA256
        )
        self.assertEqual(audit["inputs"]["results_sha256"], EXPECTED_RESULTS_SHA256)
        self.assertEqual(
            audit["inputs"]["assumptions_path"],
            "analysis/washout_design_assumptions.json",
        )
        self.assertEqual(
            audit["inputs"]["results_path"],
            "analysis/washout-paired-design-simulation-run-2026-11-15/results.json",
        )

        self.assertEqual(audit["declared_scenarios"], EXPECTED_SCENARIOS)
        self.assertEqual(audit["reported_scenarios"], EXPECTED_SCENARIOS)
        self.assertEqual(audit["declared_scenario_count"], 4)
        self.assertEqual(audit["reported_scenario_count"], 4)
        self.assertEqual(audit["total_observed_records"], 68)
        self.assertEqual(audit["total_arm_records"], 136)
        self.assertEqual(audit["old_fraction_readouts_checked"], 136)

        rows = {row["scenario_id"]: row for row in audit["per_scenario_counts"]}
        self.assertEqual(set(rows), set(EXPECTED_SCENARIOS))
        for scenario_id, row in rows.items():
            with self.subTest(scenario_id=scenario_id):
                self.assertEqual(row["total_observed_records"], 17)
                self.assertEqual(
                    row["total_record_status_counts"],
                    {
                        "evaluable": 17,
                        "unevaluable": 0,
                        "missing": 0,
                        "total_records": 17,
                    },
                )
                self.assertEqual(
                    row["total_arm_status_counts"],
                    {
                        "evaluable": 34,
                        "unevaluable": 0,
                        "missing": 0,
                        "total_arm_records": 34,
                    },
                )
                self.assertIs(row["old_fraction_present_in_every_readout"], True)
                self.assertEqual(row["undeclared_designs"], [])
                self.assertEqual(set(row["designs"]), {"full", "reduced", "minimal"})
                expected_pairs = {"full": 9, "reduced": 4, "minimal": 4}
                for design_name, expected in expected_pairs.items():
                    design_row = row["designs"][design_name]
                    self.assertEqual(design_row["declared_expected_pairs"], expected)
                    self.assertEqual(design_row["observed_records"], expected)
                    self.assertEqual(design_row["declared_pairs_without_records"], 0)
                    self.assertEqual(design_row["records_outside_declared_design"], 0)
                    self.assertIs(
                        design_row["old_fraction_present_in_every_readout"], True
                    )
                    self.assertEqual(design_row["readouts_checked"], expected * 2)

    def test_audit_output_is_deterministic_and_free_of_forbidden_keys(self):
        first = audit_scenario_coverage_files(DEFAULT_ASSUMPTIONS, DEFAULT_RESULTS)
        second = audit_scenario_coverage_files(DEFAULT_ASSUMPTIONS, DEFAULT_RESULTS)
        self.assertEqual(serialize_audit(first), serialize_audit(second))
        payload = serialize_audit(first)
        self.assertTrue(payload.endswith("\n"))
        self.assertEqual(serialize_audit(json.loads(payload)), payload)

        violations: list[str] = []

        def walk(value, path):
            if isinstance(value, dict):
                for key, child in value.items():
                    if _is_forbidden_key(key):
                        violations.append(f"{path}.{key}")
                    walk(child, f"{path}.{key}")
            elif isinstance(value, list):
                for index, child in enumerate(value):
                    walk(child, f"{path}[{index}]")

        walk(first["per_scenario_counts"], "audit.per_scenario_counts")
        self.assertEqual(violations, [])

    def test_fixture_mode_passes_and_pins_fixture_hash(self):
        assumptions, results = load_real_documents()
        with tempfile.TemporaryDirectory() as tmp:
            fixture_path = write_fixture(tmp, assumptions, results)
            audit = audit_scenario_coverage_fixture(fixture_path)
            expected_fixture_sha256 = sha256_file(fixture_path)
            expected_fixture_path = fixture_path.as_posix()
        self.assertEqual(audit["schema"], AUDIT_SCHEMA)
        self.assertEqual(audit["inputs"]["mode"], "fixture")
        self.assertEqual(audit["inputs"]["fixture_sha256"], expected_fixture_sha256)
        self.assertEqual(audit["inputs"]["fixture_path"], expected_fixture_path)
        self.assertEqual(audit["declared_scenarios"], EXPECTED_SCENARIOS)
        self.assertEqual(audit["total_observed_records"], 68)

        direct = audit_scenario_coverage(assumptions, results)
        self.assertEqual(
            audit["per_scenario_counts"], direct["per_scenario_counts"]
        )

    def test_rejects_declared_scenario_missing_from_results(self):
        assumptions, results = load_real_documents()
        results["scenarios"] = [
            scenario
            for scenario in results["scenarios"]
            if scenario["name"] != "ratio_2_00"
        ]
        with self.assertRaisesRegex(
            ScenarioCoverageAuditError, "missing from results"
        ) as ctx:
            audit_scenario_coverage(assumptions, results)
        self.assertIn("ratio_2_00", str(ctx.exception))

    def test_rejects_reported_scenario_not_declared(self):
        assumptions, results = load_real_documents()
        assumptions["scenarios"] = [
            scenario
            for scenario in assumptions["scenarios"]
            if scenario["name"] != "ratio_1_00"
        ]
        with self.assertRaisesRegex(
            ScenarioCoverageAuditError, "not declared in assumptions"
        ) as ctx:
            audit_scenario_coverage(assumptions, results)
        self.assertIn("ratio_1_00", str(ctx.exception))

    def test_rejects_dropped_old_fraction_readout(self):
        assumptions, results = load_real_documents()

        tampered = copy.deepcopy(results)
        tampered["scenarios"][0]["designs"]["full"]["records"][0]["arms"][
            "KT-939_synthetic"
        ]["readout_flags"]["old_fraction"] = False
        with self.assertRaisesRegex(ScenarioCoverageAuditError, "old_fraction"):
            audit_scenario_coverage(assumptions, tampered)

        tampered = copy.deepcopy(results)
        del tampered["scenarios"][1]["designs"]["reduced"]["records"][0]["arms"][
            "thiamidol_synthetic"
        ]["readout_flags"]["old_fraction"]
        with self.assertRaisesRegex(ScenarioCoverageAuditError, "old_fraction"):
            audit_scenario_coverage(assumptions, tampered)

        tampered = copy.deepcopy(results)
        tampered["scenarios"][2]["designs"]["minimal"]["records"][0]["arms"][
            "thiamidol_synthetic"
        ]["readout_flags"] = {}
        with self.assertRaisesRegex(ScenarioCoverageAuditError, "old_fraction"):
            audit_scenario_coverage(assumptions, tampered)

    def test_rejects_pooled_and_wilson_key_injection(self):
        for key in (
            "pooled_summary",
            "scenario_aggregate",
            "cross_scenario_summary",
            "matched_aggregate",
            "wilson_95_interval",
            "scenario_pooled",
        ):
            for location in ("results_top", "assumptions_top", "scenario", "record", "arm"):
                assumptions, results = load_real_documents()
                if location == "results_top":
                    results[key] = {"value": 1}
                elif location == "assumptions_top":
                    assumptions[key] = {"value": 1}
                elif location == "scenario":
                    results["scenarios"][0][key] = {"value": 1}
                elif location == "record":
                    results["scenarios"][0]["designs"]["full"]["records"][0][key] = 1
                else:
                    results["scenarios"][0]["designs"]["full"]["records"][0]["arms"][
                        "KT-939_synthetic"
                    ][key] = 1
                with self.subTest(key=key, location=location):
                    with self.assertRaisesRegex(
                        ScenarioCoverageAuditError,
                        "Forbidden pooled or inferential reporting fields",
                    ):
                        audit_scenario_coverage(assumptions, results)

    def test_rejects_duplicate_scenario_ids(self):
        assumptions, results = load_real_documents()
        duplicated = copy.deepcopy(assumptions)
        duplicated["scenarios"].append(copy.deepcopy(duplicated["scenarios"][0]))
        with self.assertRaisesRegex(
            ScenarioCoverageAuditError, "Duplicate declared scenario"
        ):
            audit_scenario_coverage(duplicated, results)

        assumptions, results = load_real_documents()
        duplicated = copy.deepcopy(results)
        duplicated["scenarios"].append(copy.deepcopy(duplicated["scenarios"][0]))
        with self.assertRaisesRegex(
            ScenarioCoverageAuditError, "Duplicate reported scenario"
        ):
            audit_scenario_coverage(assumptions, duplicated)

    def test_rejects_duplicate_system_replicate_pair_within_design(self):
        assumptions, results = load_real_documents()
        records = results["scenarios"][0]["designs"]["full"]["records"]
        records.append(copy.deepcopy(records[0]))
        with self.assertRaisesRegex(
            ScenarioCoverageAuditError, "duplicate \\(system, replicate\\) pair"
        ):
            audit_scenario_coverage(assumptions, results)

    def test_rejects_unknown_decision_or_arm_status(self):
        assumptions, results = load_real_documents()

        tampered = copy.deepcopy(results)
        tampered["scenarios"][0]["designs"]["full"]["records"][0]["decision"][
            "status"
        ] = "unreviewed"
        with self.assertRaisesRegex(ScenarioCoverageAuditError, "is unknown"):
            audit_scenario_coverage(assumptions, tampered)

        tampered = copy.deepcopy(results)
        tampered["scenarios"][0]["designs"]["full"]["records"][0]["arms"][
            "KT-939_synthetic"
        ]["status"] = "partial"
        with self.assertRaisesRegex(ScenarioCoverageAuditError, "is unknown"):
            audit_scenario_coverage(assumptions, tampered)

    def test_counts_missing_statuses_descriptively(self):
        assumptions, results = load_real_documents()
        record = results["scenarios"][0]["designs"]["full"]["records"][0]
        record["decision"] = None
        del record["arms"]["thiamidol_synthetic"]["status"]
        audit = audit_scenario_coverage(assumptions, results)
        row = next(
            row
            for row in audit["per_scenario_counts"]
            if row["scenario_id"] == "ratio_1_00"
        )
        self.assertEqual(row["total_record_status_counts"]["missing"], 1)
        self.assertEqual(row["total_record_status_counts"]["evaluable"], 16)
        self.assertEqual(row["total_arm_status_counts"]["missing"], 1)
        self.assertEqual(row["total_arm_status_counts"]["evaluable"], 33)

    def test_rejects_ratio_mismatch_between_declared_and_reported(self):
        assumptions, results = load_real_documents()
        assumptions["scenarios"][0]["half_time_ratio"] = 1.01
        with self.assertRaisesRegex(ScenarioCoverageAuditError, "half_time_ratio"):
            audit_scenario_coverage(assumptions, results)

    def test_rejects_fixture_schema_violations(self):
        assumptions, results = load_real_documents()
        with tempfile.TemporaryDirectory() as tmp:
            no_schema = Path(tmp) / "no-schema.json"
            no_schema.write_text(
                json.dumps({"assumptions": assumptions, "results": results}),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ScenarioCoverageAuditError, "fixture.schema"):
                audit_scenario_coverage_fixture(no_schema)

            wrong_schema = Path(tmp) / "wrong-schema.json"
            wrong_schema.write_text(
                json.dumps(
                    {
                        "schema": "something-else/1",
                        "assumptions": assumptions,
                        "results": results,
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ScenarioCoverageAuditError, "fixture.schema"):
                audit_scenario_coverage_fixture(wrong_schema)

            missing_results = Path(tmp) / "missing-results.json"
            missing_results.write_text(
                json.dumps({"schema": FIXTURE_SCHEMA, "assumptions": assumptions}),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ScenarioCoverageAuditError, "fixture.results"):
                audit_scenario_coverage_fixture(missing_results)

            duplicate_keys = Path(tmp) / "duplicate-keys.json"
            duplicate_keys.write_text(
                '{"schema": "%s", "assumptions": {}, "assumptions": {}}' % FIXTURE_SCHEMA,
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ScenarioCoverageAuditError, "duplicate JSON key"):
                audit_scenario_coverage_fixture(duplicate_keys)

            nonfinite = Path(tmp) / "nonfinite.json"
            payload = {
                "schema": FIXTURE_SCHEMA,
                "assumptions": assumptions,
                "results": results,
            }
            payload["assumptions"]["scenarios"][0]["half_time_ratio"] = float("nan")
            nonfinite.write_text(
                json.dumps(payload, allow_nan=True), encoding="utf-8"
            )
            with self.assertRaisesRegex(
                ScenarioCoverageAuditError, "non-finite JSON constant"
            ):
                audit_scenario_coverage_fixture(nonfinite)

    def test_rejects_non_synthetic_or_wrong_schema_results(self):
        assumptions, results = load_real_documents()
        results["data_kind"] = "measured"
        with self.assertRaisesRegex(ScenarioCoverageAuditError, "data_kind"):
            audit_scenario_coverage(assumptions, results)

        assumptions, results = load_real_documents()
        results["schema_version"] = "washout-paired-design-simulation/1"
        with self.assertRaisesRegex(ScenarioCoverageAuditError, "schema_version"):
            audit_scenario_coverage(assumptions, results)


class ScenarioCoverageCliTests(unittest.TestCase):
    def test_cli_stdout_matches_file_bytes_and_refuses_overwrite(self):
        first = run_cli()
        self.assertEqual(first.returncode, 0, first.stderr)
        payload = json.loads(first.stdout)
        self.assertEqual(payload["schema"], AUDIT_SCHEMA)
        self.assertEqual(payload["inputs"]["results_sha256"], EXPECTED_RESULTS_SHA256)

        second = run_cli()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(first.stdout, second.stdout)

        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "coverage-audit.json"
            write_proc = run_cli("--out", str(out_path))
            self.assertEqual(write_proc.returncode, 0, write_proc.stderr)
            self.assertEqual(out_path.read_text(encoding="utf-8"), first.stdout)

            original = out_path.read_text(encoding="utf-8")
            overwrite_proc = run_cli("--out", str(out_path))
            self.assertEqual(overwrite_proc.returncode, 2)
            self.assertIn("already exists", overwrite_proc.stderr)
            self.assertEqual(out_path.read_text(encoding="utf-8"), original)

    def test_cli_fixture_mode_matches_default_audit_and_fails_closed(self):
        assumptions, results = load_real_documents()
        with tempfile.TemporaryDirectory() as tmp:
            fixture_path = write_fixture(tmp, assumptions, results)
            fixture_proc = run_cli("--fixture", str(fixture_path))
            self.assertEqual(fixture_proc.returncode, 0, fixture_proc.stderr)
            fixture_payload = json.loads(fixture_proc.stdout)
            default_payload = json.loads(run_cli().stdout)
            self.assertEqual(
                fixture_payload["per_scenario_counts"],
                default_payload["per_scenario_counts"],
            )
            self.assertEqual(fixture_payload["inputs"]["mode"], "fixture")

            tampered = copy.deepcopy(results)
            tampered["scenarios"][0]["designs"]["full"]["records"][0]["arms"][
                "KT-939_synthetic"
            ]["readout_flags"]["old_fraction"] = False
            tampered_path = write_fixture(
                tmp, assumptions, tampered
            )  # same path: overwrite the valid fixture
            tampered_proc = run_cli("--fixture", str(tampered_path))
            self.assertEqual(tampered_proc.returncode, 2)
            self.assertIn("old_fraction", tampered_proc.stderr)

            conflict_proc = run_cli(
                "--fixture", str(tampered_path), "--assumptions", str(DEFAULT_ASSUMPTIONS)
            )
            self.assertEqual(conflict_proc.returncode, 2)
            self.assertIn("cannot be combined", conflict_proc.stderr)

    def test_cli_missing_scenario_fixture_exits_two(self):
        assumptions, results = load_real_documents()
        results["scenarios"] = [
            scenario
            for scenario in results["scenarios"]
            if scenario["name"] != "ratio_1_50"
        ]
        with tempfile.TemporaryDirectory() as tmp:
            fixture_path = write_fixture(tmp, assumptions, results)
            proc = run_cli("--fixture", str(fixture_path))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("ratio_1_50", proc.stderr)
        self.assertIn("missing from results", proc.stderr)


if __name__ == "__main__":
    unittest.main()
