"""Read-only reporting-invariant regressions for the archived paired washout run."""
from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
import unittest
from pathlib import Path

from verify_artifacts import (
    FORBIDDEN_REPORTING_KEYS,
    digest,
    verify_paired_washout,
    verify_reporting_invariants,
)

ROOT = Path(__file__).resolve().parent
RUN = ROOT / "washout-paired-design-simulation-run-2026-11-15"
ASSUMPTIONS = ROOT / "washout_design_assumptions.json"
EXPECTED_RESULTS_SHA256 = "15b93eb9598093d710c57f0074604968c39dd5fecc1f778e75523a8d2ad3a11d"
DESIGN_COUNTS = {"full": 9, "reduced": 4, "minimal": 4}


def archived_results():
    return json.loads((RUN / "results.json").read_text(encoding="utf-8"))


class ArchivedInvariantTests(unittest.TestCase):
    def test_archived_run_satisfies_reporting_invariants(self):
        results = archived_results()
        report = verify_reporting_invariants(results)
        self.assertEqual(report["scenarios"], 4)
        self.assertEqual(report["designs_per_scenario"], 3)
        self.assertEqual(report["scenario_design_summaries"], 12)
        self.assertEqual(report["primary_records"], 68)
        self.assertEqual(report["arm_records"], 136)
        self.assertEqual(report["required_readouts"], ["total", "old_fraction", "compound"])
        self.assertEqual(report["forbidden_fields_absent"], sorted(FORBIDDEN_REPORTING_KEYS))
        self.assertTrue(report["scenario_design_counts_separate"])
        self.assertTrue(report["isotope_readout_mandatory"])
        self.assertEqual(report["unknown_decision_statuses"], 0)

    def test_archived_counts_stay_within_each_scenario_and_design(self):
        results = archived_results()
        for scenario in results["scenarios"]:
            with self.subTest(scenario=scenario["name"]):
                self.assertEqual(set(scenario), {"name", "half_time_ratio", "designs"})
                self.assertEqual(set(scenario["designs"]), set(DESIGN_COUNTS))
                for design_name, output in scenario["designs"].items():
                    summary = output["summary"]
                    records = output["records"]
                    self.assertEqual(summary["n_pairs"], DESIGN_COUNTS[design_name])
                    self.assertEqual(summary["n_pairs"], len(records))
                    self.assertIn("within_one_scenario_design_only", summary["summary_semantics"])
                    self.assertIn("scenario_pooling", summary["summary_semantics"])
                    self.assertEqual(
                        output["no_isotope_control"]["primary_summary"]["n_pairs"],
                        len(records),
                    )
                    self.assertEqual(
                        output["no_isotope_control"]["no_isotope_summary"]["n_pairs"],
                        len(records),
                    )
                    for record in records:
                        self.assertEqual(record["scenario"], scenario["name"])
                        self.assertEqual(record["design"], design_name)
                        self.assertEqual(
                            record["scenario_half_time_ratio"],
                            scenario["half_time_ratio"],
                        )
                        for arm in record["arms"].values():
                            self.assertEqual(
                                arm["readout_flags"],
                                {"total": True, "old_fraction": True, "compound": True},
                            )

    def test_archived_bytes_and_receipt_remain_read_only(self):
        tracked = [
            RUN / "results.json",
            RUN / "MODEL_REPORT.md",
            RUN / "receipt.json",
            ASSUMPTIONS,
        ]
        before = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in tracked}
        report = verify_paired_washout(RUN, ASSUMPTIONS)
        self.assertEqual((report["outputs_verified"], report["sources_verified"]), (2, 4))
        self.assertEqual(digest(RUN / "results.json"), EXPECTED_RESULTS_SHA256)
        verify_reporting_invariants(archived_results())
        after = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in tracked}
        self.assertEqual(after, before)

    def test_cli_reports_invariants_after_receipt_verification(self):
        output = subprocess.check_output([
            sys.executable, str(ROOT / "verify_artifacts.py"),
            "--paired-washout", str(RUN), "--compare-nested",
        ])
        report = json.loads(output)
        self.assertEqual((report["outputs_verified"], report["sources_verified"]), (2, 4))
        self.assertEqual(report["reporting_invariants"]["primary_records"], 68)
        self.assertEqual(report["reporting_invariants"]["arm_records"], 136)


class FailClosedMutationTests(unittest.TestCase):
    def assert_rejected(self, results, pattern):
        with self.assertRaisesRegex(ValueError, pattern):
            verify_reporting_invariants(results)

    def test_forbidden_pooled_or_inferential_fields_are_rejected_anywhere(self):
        for forbidden in sorted(FORBIDDEN_REPORTING_KEYS):
            for location in ("top", "summary", "record", "control"):
                results = archived_results()
                if location == "top":
                    results[forbidden] = {"value": 1}
                elif location == "summary":
                    results["scenarios"][0]["designs"]["full"]["summary"][forbidden] = {"value": 1}
                elif location == "record":
                    results["scenarios"][0]["designs"]["full"]["records"][0][forbidden] = {"value": 1}
                else:
                    results["scenarios"][0]["designs"]["full"]["no_isotope_control"][forbidden] = {
                        "value": 1
                    }
                with self.subTest(field=forbidden, location=location):
                    self.assert_rejected(results, "Forbidden pooled or inferential reporting fields")

    def test_wilson_prefixed_fields_are_rejected(self):
        results = archived_results()
        results["scenarios"][0]["designs"]["minimal"]["summary"]["wilson_95_interval_upper"] = 1.0
        self.assert_rejected(results, "Forbidden pooled or inferential reporting fields")

    def test_pooled_matched_and_wilson_key_families_are_rejected_at_every_depth(self):
        variants = (
            "pooled", "Pooled", "POOLED", "pooled_records", "pooled_primary",
            "pooled_scenario", "scenario_pooled", "records_pooled", "matched_aggregate",
            "matched_aggregate_by_site", "wilson", "wilson_score_interval",
            "wilson_95_interval_upper",
        )
        for key in variants:
            for location in ("top", "summary", "deep", "record", "arm", "control"):
                results = archived_results()
                if location == "top":
                    results[key] = {"value": 1}
                elif location == "summary":
                    results["scenarios"][0]["designs"]["full"]["summary"][key] = 1
                elif location == "deep":
                    results["scenarios"][0]["designs"]["full"]["summary"][
                        "decision_counts"][key] = 1
                elif location == "record":
                    results["scenarios"][0]["designs"]["full"]["records"][0][key] = 1
                elif location == "arm":
                    results["scenarios"][0]["designs"]["full"]["records"][0]["arms"][
                        "KT-939_synthetic"][key] = 1
                else:
                    results["scenarios"][0]["designs"]["full"]["no_isotope_control"][key] = 1
                with self.subTest(key=key, location=location):
                    self.assert_rejected(results, "Forbidden pooled or inferential reporting fields")

    def test_scenario_pooling_and_mixed_summaries_are_rejected(self):
        for key in ("summary", "decision_counts", "aggregate"):
            results = archived_results()
            results[key] = {"n_pairs": 68}
            with self.subTest(key=key):
                self.assert_rejected(results, "Scenario-pooled top-level field is forbidden")

        results = archived_results()
        results["pooled_summary"] = {"n_pairs": 68}
        self.assert_rejected(results, "Forbidden pooled or inferential reporting fields")

        results = archived_results()
        results["scenarios"][0]["summary"] = {"n_pairs": 17}
        self.assert_rejected(results, "must not mix designs or carry a pooled summary")

        results = archived_results()
        results["scenarios"][0]["designs"]["full"]["summary"]["n_pairs"] = 68
        self.assert_rejected(results, "summary counts must stay within that scenario/design")

        results = archived_results()
        results["scenarios"][0]["designs"]["full"]["summary"]["summary_semantics"] = "descriptive"
        self.assert_rejected(results, "descriptive, unpooled semantics")

        results = archived_results()
        results["scenarios"][0]["designs"]["full"]["extra_summary"] = {"n_pairs": 9}
        self.assert_rejected(results, "output fields must stay limited")

        results = archived_results()
        results["scenarios"][0]["designs"]["full"]["summary"]["n_pairs"] = True
        self.assert_rejected(results, "summary counts must stay within that scenario/design")

    def test_missing_mandatory_readouts_are_rejected(self):
        for readout in ("total", "old_fraction", "compound"):
            results = archived_results()
            results["designs"]["full"]["readout_flags"][readout] = False
            with self.subTest(design_readout=readout):
                self.assert_rejected(results, "must retain total melanin, isotope old_fraction")

            results = archived_results()
            results["scenarios"][0]["designs"]["full"]["records"][0]["arms"][
                "KT-939_synthetic"]["readout_flags"][readout] = False
            with self.subTest(arm_readout=readout):
                self.assert_rejected(results, "must retain total melanin, isotope old_fraction")

        results = archived_results()
        results["isotope_readout"]["required"] = False
        self.assert_rejected(results, "isotope old_fraction readout must remain mandatory")

        results = archived_results()
        results["negative_controls"]["no_isotope"]["status"] = "optional"
        self.assert_rejected(results, "diagnostic-only negative controls")

    def test_isotope_blocks_require_exact_keys_and_reject_contradictions(self):
        results = archived_results()
        results["designs"]["full"]["isotope_readout"] = {"required": False}
        self.assert_rejected(results, "declaration must contain only")

        results = archived_results()
        results["designs"]["minimal"]["enabled"] = False
        self.assert_rejected(results, "declaration must contain only")

        results = archived_results()
        results["isotope_readout"]["enabled"] = False
        self.assert_rejected(results, "isotope old_fraction readout must remain mandatory")

        results = archived_results()
        results["isotope_readout"]["interpretation"] = "optional_readout"
        self.assert_rejected(results, "isotope old_fraction readout must remain mandatory")

        results = archived_results()
        results["isotope_readout"]["fit_field"] = "total"
        self.assert_rejected(results, "isotope old_fraction readout must remain mandatory")

    def test_unknown_decision_status_is_rejected_for_every_design(self):
        for design_name in ("full", "reduced", "minimal"):
            results = archived_results()
            results["scenarios"][0]["designs"][design_name]["records"][-1]["decision"] = {
                "status": "unreviewed"
            }
            with self.subTest(design=design_name):
                self.assert_rejected(results, "Unknown synthetic decision status")

    def test_duplicate_scenario_names_and_wrong_labels_are_rejected(self):
        results = archived_results()
        results["scenarios"].append(copy.deepcopy(results["scenarios"][0]))
        self.assert_rejected(results, "Scenario names must be nonempty and unique")

        results = archived_results()
        results["scenarios"][0]["designs"]["full"]["records"][0]["design"] = "minimal"
        self.assert_rejected(results, "record labels must match their enclosing design")

        results = archived_results()
        results["scenarios"][0]["designs"]["full"]["records"][0]["scenario_half_time_ratio"] = 2.0
        self.assert_rejected(results, "record ratio must match its enclosing scenario")


if __name__ == "__main__":
    unittest.main()
