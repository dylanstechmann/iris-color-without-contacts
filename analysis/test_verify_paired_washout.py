import json
from collections import Counter
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from verify_artifacts import DECISION_FIELDS, compare_nested_designs, digest, verify_paired_washout


class PairedReceiptTest(unittest.TestCase):
    def test_pinned_results_with_duplicate_fields_are_rejected_by_comparison(self):
        root = Path(__file__).resolve().parent
        with TemporaryDirectory() as tmp:
            run = Path(tmp) / "archive"
            shutil.copytree(root / "washout-paired-design-simulation-run-2026-11-15", run)
            results = run / "results.json"
            original = results.read_bytes()
            ambiguous = original.replace(b'"replicate":', b'"replicate": 99, "replicate":', 1)
            self.assertNotEqual(original, ambiguous)
            results.write_bytes(ambiguous)
            receipt_path = run / "receipt.json"
            receipt = json.loads(receipt_path.read_bytes())
            receipt["outputs"]["results.json"] = {
                "sha256": digest(results), "bytes": len(ambiguous),
            }
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
            outcome = subprocess.run(
                [sys.executable, str(root / "verify_artifacts.py"),
                 "--paired-washout", str(run), "--compare-nested"],
                capture_output=True, text=True,
            )
            self.assertEqual(outcome.returncode, 2)
            self.assertIn("Duplicate archive JSON field: replicate", outcome.stderr)

    def test_cli_reproduces_archive_cutoff_example(self):
        root = Path(__file__).resolve().parent
        run = root / "washout-paired-design-simulation-run-2026-11-15"
        expected_receipt = digest(run / "receipt.json")
        output = subprocess.check_output([
            sys.executable, str(root / "verify_artifacts.py"),
            "--paired-washout", str(run), "--receipt-sha256", expected_receipt,
            "--compare-nested", "--ratio-cutoff", "1.497",
        ])
        report = json.loads(output)
        self.assertEqual((report["outputs_verified"], report["sources_verified"]), (2, 4))
        self.assertEqual(report["receipt_sha256"], expected_receipt)
        comparisons = report["nested_design_comparison"]["comparisons"]
        self.assertEqual(len(comparisons), 12)
        boundary = next(row for row in comparisons
                        if row["scenario"] == "ratio_1_50" and row["baseline_design"] == "full"
                        and row["nested_design"] == "minimal")
        self.assertEqual(boundary["matched_pairs"], 4)
        counts = {row["cutoff"]: row["disagreements"]
                  for row in boundary["ratio_only_cutoff_sensitivity"]["counts"]}
        self.assertEqual(counts, {1.49: 0, 1.497: 1, 1.5: 0, 1.51: 0})
        disagreeing_systems = []
        for system, row in boundary["by_system"].items():
            system_counts = {count["cutoff"]: count
                             for count in row["ratio_only_cutoff_sensitivity"]["counts"]}
            self.assertEqual(set(system_counts), {1.49, 1.497, 1.50, 1.51})
            if system_counts[1.497]["disagreements"]:
                disagreeing_systems.append(system)
                self.assertEqual(system_counts[1.497]["baseline_below"],
                                 system_counts[1.497]["nested_below"] + 1)
                self.assertTrue(any(
                    window["system"] == system
                    and window["lower_exclusive"] < 1.497 <= window["upper_inclusive"]
                    for window in row["ratio_only_cutoff_sensitivity"]["disagreement_windows"]
                ))
        self.assertEqual(disagreeing_systems, ["MNT-1"])

    def test_cli_scenario_summary_matches_archived_pair_counts(self):
        root = Path(__file__).resolve().parent
        output = subprocess.check_output([
            sys.executable, str(root / "verify_artifacts.py"),
            "--paired-washout", str(root / "washout-paired-design-simulation-run-2026-11-15"),
            "--compare-nested", "--scenario-summary", "--ratio-cutoff", "1.497",
        ])
        report = json.loads(output)
        self.assertEqual((report["outputs_verified"], report["sources_verified"]), (2, 4))
        scenarios = report["scenario_summary"]["scenarios"]
        self.assertEqual(set(scenarios), {"ratio_1_00", "ratio_1_25", "ratio_1_50", "ratio_2_00"})
        for name, row in scenarios.items():
            with self.subTest(scenario=name):
                self.assertEqual(row["observed_pairs_by_design"],
                                 {"full": 9, "reduced": 4, "minimal": 4})
                self.assertEqual(row["pairs_in_any_design"], 9)
                self.assertEqual(row["shared_evaluable_pairs"], 4)
                self.assertEqual(row["unevaluable_within_shared_pairs"], 0)
                self.assertEqual(set(row["by_system"]), {"MNT-1", "synthetic_donor_1", "synthetic_donor_2"})
                for system in ("MNT-1", "synthetic_donor_1"):
                    self.assertEqual(row["by_system"][system], {
                        "observed_pairs_by_design": {"full": 3, "reduced": 2, "minimal": 2},
                        "pairs_in_any_design": 3, "matched_pairs": 2,
                        "shared_evaluable_pairs": 2, "unevaluable_within_shared_pairs": 0,
                    })
                self.assertEqual(row["by_system"]["synthetic_donor_2"], {
                    "observed_pairs_by_design": {"full": 3, "reduced": 0, "minimal": 0},
                    "pairs_in_any_design": 3, "matched_pairs": 0,
                    "shared_evaluable_pairs": 0, "unevaluable_within_shared_pairs": 0,
                })
                for field in ("pairs_in_any_design", "shared_evaluable_pairs",
                              "unevaluable_within_shared_pairs"):
                    self.assertEqual(sum(stratum[field] for stratum in row["by_system"].values()), row[field])
                for design, count in row["observed_pairs_by_design"].items():
                    self.assertEqual(sum(stratum["observed_pairs_by_design"][design]
                                         for stratum in row["by_system"].values()), count)
        comparisons = report["nested_design_comparison"]["comparisons"]
        for comparison in comparisons:
            with self.subTest(scenario=comparison["scenario"], baseline=comparison["baseline_design"],
                              nested=comparison["nested_design"]):
                strata = comparison["by_system"].values()
                for field in ("matched_pairs", "baseline_only_pairs", "ratio_change_evaluable_pairs"):
                    self.assertEqual(sum(row[field] for row in strata), comparison[field])
                for field, transitions in comparison["conditions"].items():
                    system_transitions = Counter()
                    for row in strata:
                        system_transitions.update(row["conditions"][field])
                    self.assertEqual(dict(system_transitions), transitions)
                for count in comparison["ratio_only_cutoff_sensitivity"]["counts"]:
                    cutoff = count["cutoff"]
                    for field in ("baseline_below", "nested_below", "disagreements"):
                        self.assertEqual(sum(next(row_count[field] for row_count in
                                                  row["ratio_only_cutoff_sensitivity"]["counts"]
                                                  if row_count["cutoff"] == cutoff) for row in strata), count[field])
        self.assertIn("not independent observations", report["scenario_summary"]["interpretation"])

    def test_nested_comparison_matches_pair_identity_and_preserves_not_evaluable(self):
        def fit(replicate, ratio):
            if ratio is None:
                decision = {"status": "not_evaluable"}
            else:
                decision = dict.fromkeys(DECISION_FIELDS, ratio < 1.50)
                decision.update(status="evaluable", symmetric_half_time_ratio=ratio)
            return {"system": "synthetic_donor", "replicate": replicate, "decision": decision}

        results = {
            "schema_version": "washout-paired-design-simulation/2", "data_kind": "synthetic",
            "proposed_decision_metadata": {"symmetric_half_time_ratio": {"threshold": 1.50}},
            "scenarios": [{
                "name": "ratio_1_50", "half_time_ratio": 1.50,
                "designs": {
                    "full": {"records": [fit(0, 1.25), fit(1, 1.75), fit(2, 1.0)]},
                    "reduced": {"records": [fit(1, None), fit(0, 1.50)]},
                    "minimal": {"records": [fit(0, 1.50)]},
                },
            }],
        }
        rows = compare_nested_designs(results, additional_cutoffs=[1.497, 1.50])["comparisons"]
        self.assertEqual(len(rows), 3)
        row = rows[0]
        self.assertEqual((row["matched_pairs"], row["baseline_only_pairs"]), (2, 1))
        self.assertEqual(row["conditions"][DECISION_FIELDS[0]], {"met_to_unmet": 1, "unmet_to_not_evaluable": 1})
        self.assertEqual((row["ratio_change_evaluable_pairs"], row["median_absolute_ratio_change"]), (1, 0.25))
        sensitivity = row["ratio_only_cutoff_sensitivity"]
        self.assertEqual(sensitivity["counts"], [
            {"cutoff": 1.49, "baseline_below": 1, "nested_below": 0, "disagreements": 1},
            {"cutoff": 1.497, "baseline_below": 1, "nested_below": 0, "disagreements": 1},
            {"cutoff": 1.50, "baseline_below": 1, "nested_below": 0, "disagreements": 1},
            {"cutoff": 1.51, "baseline_below": 1, "nested_below": 1, "disagreements": 0},
        ])
        self.assertEqual(sensitivity["disagreement_windows"], [{
            "system": "synthetic_donor", "replicate": 0,
            "baseline_ratio": 1.25, "nested_ratio": 1.50,
            "lower_exclusive": 1.25, "upper_inclusive": 1.50,
        }])
        for invalid in (float("nan"), float("inf"), True, 0.9):
            results["scenarios"][0]["designs"]["minimal"]["records"] = [fit(0, invalid)]
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "finite symmetric"):
                compare_nested_designs(results)
        results["scenarios"][0]["designs"]["minimal"]["records"] = [fit(2, 1.25)]
        with self.assertRaisesRegex(ValueError, "minimal pairs nested in reduced"):
            compare_nested_designs(results)

    def test_three_design_agreement_uses_only_common_pairs_and_preserves_missing_fits(self):
        def record(rep, ratio):
            decision = dict.fromkeys(DECISION_FIELDS, False)
            decision["status"] = "not_evaluable" if ratio is None else "evaluable"
            decision["symmetric_half_time_ratio"] = ratio
            return {"system": "fixture", "replicate": rep, "decision": decision}

        designs = {
            "full": [record(3, None), record(2, 1.4), record(1, 1.6), record(0, 1.4)],
            "reduced": [record(0, 1.4), record(1, None), record(2, 1.4)],
            "minimal": [record(1, 1.6), record(0, 1.5)],
        }
        result = compare_nested_designs({
            "schema_version": "washout-paired-design-simulation/2", "data_kind": "synthetic",
            "proposed_decision_metadata": {"symmetric_half_time_ratio": {"threshold": 1.5}},
            "scenarios": [{"name": "fixture", "half_time_ratio": 1.5,
                           "designs": {key: {"records": rows} for key, rows in designs.items()}}],
        }, additional_cutoffs=[1.4])
        report, = result["three_design_ratio_agreement"]
        self.assertEqual(report["pairs_in_any_design"], 4)
        self.assertEqual(report["coverage_by_design"], {
            "full": {"observed_pairs": 4, "absent_pairs": 0, "observed_outside_match": 2},
            "reduced": {"observed_pairs": 3, "absent_pairs": 1, "observed_outside_match": 1},
            "minimal": {"observed_pairs": 2, "absent_pairs": 2, "observed_outside_match": 0},
        })
        self.assertEqual((report["matched_pairs"], report["evaluable_in_all_three"],
                          report["unevaluable_in_one_or_more"]), (2, 1, 1))
        self.assertEqual(report["excluded_from_ratio_agreement"], [
            {"system": "fixture", "replicate": 1, "absent_designs": [], "unevaluable_designs": ["reduced"]},
            {"system": "fixture", "replicate": 2, "absent_designs": ["minimal"], "unevaluable_designs": []},
            {"system": "fixture", "replicate": 3, "absent_designs": ["reduced", "minimal"],
             "unevaluable_designs": ["full"]},
        ])
        self.assertEqual([(row["cutoff"], row["all_below"], row["all_at_or_above"], row["designs_disagree"])
                          for row in report["counts"]],
                         [(1.4, 0, 1, 0), (1.49, 0, 0, 1), (1.50, 0, 0, 1), (1.51, 1, 0, 0)])

    def test_verifies_complete_receipt_and_rejects_missing_or_tampered_output(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp)
            run = source / "run"
            run.mkdir()
            assumptions = source / "config.json"
            assumptions.write_text("{}", encoding="utf-8")
            sources = {}
            for name in ("simulate_washout_design.py", "washout_design.py", "washout_model.py", "fit_washout.py"):
                path = source / name
                path.write_text(name, encoding="utf-8")
                sources[name] = digest(path)
            outputs = {}
            for name in ("results.json", "MODEL_REPORT.md"):
                path = run / name
                path.write_text("example", encoding="utf-8")
                outputs[name] = {"bytes": path.stat().st_size, "sha256": digest(path)}
            receipt = {
                "schema_version": "washout-paired-design-simulation-receipt/2",
                "assumptions_sha256": digest(assumptions),
                "script_sha256": sources["simulate_washout_design.py"],
                "analysis_scripts": sources,
                "outputs": outputs,
            }
            receipt_path = run / "receipt.json"
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
            report = verify_paired_washout(run, assumptions, source_root=source)
            self.assertEqual((report["outputs_verified"], report["sources_verified"]), (2, 4))

            original_pin = report["receipt_sha256"]
            receipt_bytes = receipt_path.read_bytes()
            with self.assertRaisesRegex(ValueError, "64 lowercase hexadecimal characters"):
                verify_paired_washout(run, assumptions, source_root=source, expected_receipt_sha256="bad")
            receipt_path.write_bytes(receipt_bytes + b"\n")
            self.assertNotEqual(verify_paired_washout(run, assumptions, source_root=source)["receipt_sha256"],
                                original_pin)
            with self.assertRaisesRegex(ValueError, "receipt differs from the expected SHA-256"):
                verify_paired_washout(run, assumptions, source_root=source, expected_receipt_sha256=original_pin)
            ambiguous = receipt_bytes.replace(b'"bytes":', b'"bytes": 999, "bytes":', 1)
            receipt_path.write_bytes(ambiguous)
            with self.assertRaisesRegex(ValueError, "Duplicate archive JSON field: bytes"):
                verify_paired_washout(run, assumptions, source_root=source)
            receipt_path.write_bytes(receipt_bytes)

            (run / "results.json").write_text("tamper!", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "output differs.*results.json"):
                verify_paired_washout(run, assumptions, source_root=source)

            del outputs["results.json"]
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "must name both output files"):
                verify_paired_washout(run, assumptions, source_root=source)


class ScenarioSummaryTests(unittest.TestCase):
    @staticmethod
    def document():
        def record(system, replicate, status, ratio=None):
            decision = {"status": status}
            if status == "evaluable":
                decision.update(dict.fromkeys(DECISION_FIELDS, ratio < 1.5),
                                symmetric_half_time_ratio=ratio)
            return {"system": system, "replicate": replicate, "decision": decision}

        designs = {
            "full": {"records": [
                record("synthetic-a", "r1", "evaluable", 1.2),
                record("synthetic-a", "r2", "evaluable", 1.4),
                record("synthetic-a", "r3", "evaluable", 1.6),
                record("synthetic-b", "r1", "evaluable", 1.3),
            ]},
            "reduced": {"records": [
                record("synthetic-a", "r1", "evaluable", 1.2),
                record("synthetic-a", "r2", "evaluable", 1.4),
            ]},
            "minimal": {"records": [
                record("synthetic-a", "r1", "not_evaluable"),
                record("synthetic-a", "r2", "evaluable", 1.4),
            ]},
        }
        return {"schema_version": "washout-paired-design-simulation/2", "data_kind": "synthetic",
                "proposed_decision_metadata": {"symmetric_half_time_ratio": {"threshold": 1.5}},
                "scenarios": [{"name": "synthetic-case", "half_time_ratio": 2.0, "designs": designs}]}

    def test_counts_per_design_system_and_shared_evaluable(self):
        from verify_artifacts import scenario_summary
        summary = scenario_summary(self.document())
        row = summary["scenarios"]["synthetic-case"]
        self.assertEqual(row["observed_pairs_by_design"], {"full": 4, "reduced": 2, "minimal": 2})
        self.assertEqual(row["pairs_in_any_design"], 4)
        self.assertEqual(row["shared_evaluable_pairs"], 1)
        self.assertEqual(row["unevaluable_within_shared_pairs"], 1)
        self.assertEqual(row["by_system"], {
            "synthetic-a": {
                "observed_pairs_by_design": {"full": 3, "reduced": 2, "minimal": 2},
                "pairs_in_any_design": 3, "matched_pairs": 2,
                "shared_evaluable_pairs": 1, "unevaluable_within_shared_pairs": 1,
            },
            "synthetic-b": {
                "observed_pairs_by_design": {"full": 1, "reduced": 0, "minimal": 0},
                "pairs_in_any_design": 1, "matched_pairs": 0,
                "shared_evaluable_pairs": 0, "unevaluable_within_shared_pairs": 0,
            },
        })
        self.assertIn("not independent observations", summary["interpretation"])

    def test_comparison_strata_preserve_absence_and_not_evaluable(self):
        comparison = next(row for row in compare_nested_designs(self.document())["comparisons"]
                          if row["baseline_design"] == "full" and row["nested_design"] == "minimal")
        self.assertEqual(comparison["by_system"]["synthetic-b"], {
            "matched_pairs": 0, "ratio_change_evaluable_pairs": 0,
            "conditions": {field: {} for field in DECISION_FIELDS},
            "ratio_only_cutoff_sensitivity": {
                "operator": "<",
                "counts": [{"cutoff": cutoff, "baseline_below": 0, "nested_below": 0, "disagreements": 0}
                           for cutoff in (1.49, 1.5, 1.51)],
                "disagreement_windows": [],
            },
            "baseline_only_pairs": 1,
        })
        stratum = comparison["by_system"]["synthetic-a"]
        self.assertEqual((stratum["matched_pairs"], stratum["baseline_only_pairs"],
                          stratum["ratio_change_evaluable_pairs"]), (2, 1, 1))
        self.assertEqual(stratum["conditions"][DECISION_FIELDS[0]],
                         {"met_to_not_evaluable": 1, "met_to_met": 1})

    def test_both_reports_reject_unknown_status_even_outside_shared_pairs(self):
        from verify_artifacts import scenario_summary

        for invalid in ({"status": "unreviewed"}, {}, None):
            for record_index in (0, -1):
                document = self.document()
                records = document["scenarios"][0]["designs"]["full"]["records"]
                records[record_index]["decision"] = invalid
                for report in (compare_nested_designs, scenario_summary):
                    with self.subTest(report=report.__name__, index=record_index, decision=invalid):
                        with self.assertRaisesRegex(ValueError, "Unknown synthetic decision status"):
                            report(document)

    def test_duplicate_scenario_names_are_rejected_in_both_reports(self):
        from verify_artifacts import scenario_summary

        document = self.document()
        document["scenarios"].append(dict(document["scenarios"][0]))
        for report in (compare_nested_designs, scenario_summary):
            with self.subTest(report=report.__name__):
                with self.assertRaisesRegex(ValueError, "Duplicate synthetic scenario name"):
                    report(document)

    def test_duplicate_pairs_and_ambiguous_system_identities_are_rejected(self):
        from verify_artifacts import scenario_summary

        for invalid_system in ("", "   ", " synthetic-a", "synthetic-a ", None, 1):
            document = self.document()
            document["scenarios"][0]["designs"]["full"]["records"][0]["system"] = invalid_system
            for report in (compare_nested_designs, scenario_summary):
                with self.subTest(report=report.__name__, system=invalid_system):
                    with self.assertRaisesRegex(ValueError, "nonempty unambiguous string"):
                        report(document)
        document = self.document()
        records = document["scenarios"][0]["designs"]["full"]["records"]
        records.append(dict(records[0]))
        for report in (compare_nested_designs, scenario_summary):
            with self.subTest(report=report.__name__):
                with self.assertRaisesRegex(ValueError, "Duplicate synthetic pair"):
                    report(document)

    def test_exclusions_keep_numeric_and_text_replicates_distinct(self):
        document = self.document()
        for design in document["scenarios"][0]["designs"].values():
            for row in design["records"]:
                row["replicate"] = {"r1": 1, "r2": "1", "r3": 3}[row["replicate"]]
        agreement, = compare_nested_designs(document)["three_design_ratio_agreement"]
        self.assertEqual(agreement["evaluable_in_all_three"], 1)
        self.assertEqual([row["replicate"] for row in agreement["excluded_from_ratio_agreement"]],
                         [1, 3, 1])
        for ambiguous in (True, 1.0, None, [], "", " r1"):
            document["scenarios"][0]["designs"]["full"]["records"][0]["replicate"] = ambiguous
            with self.subTest(ambiguous=ambiguous), self.assertRaisesRegex(ValueError, "replicate identity"):
                compare_nested_designs(document)

    def test_cli_flag_requires_compare_nested(self):
        import subprocess
        import sys
        script = Path(__file__).resolve().parent / "verify_artifacts.py"
        result = subprocess.run([sys.executable, str(script), "--scenario-summary"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("requires --compare-nested", result.stderr)
