#!/usr/bin/env python3
"""Regression tests: missing vs unevaluable strata stay distinct through the desk receipt.

The strata audit distinguishes evaluable / unevaluable / missing records; these tests
pin that the distinction survives the Research Desk receipt export as distinct counts
and per-status entries (never conflated, never coerced to zero), that unevaluable
entries keep their exclusion_reason and old_fraction readout flag, and that the pinned
wave4 scenario-coverage audit output still reproduces byte-identically.

All fixture data are synthetic. These are software reporting-invariant and
archive-identity checks, not scientific or clinical validation.
"""
from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit_scenario_coverage import (  # noqa: E402
    DEFAULT_ASSUMPTIONS,
    DEFAULT_RESULTS,
    audit_scenario_coverage_files,
    serialize_audit,
)
from audit_strata_reporting import (  # noqa: E402
    DEFAULT_FIXTURE,
    StrataAuditError,
    _is_forbidden_key,
    audit_strata_file,
    audit_strata_fixture,
    load_strict_json,
)
from export_desk_receipt import (  # noqa: E402
    DeskReceiptError,
    build_desk_receipt,
    serialize_receipt,
)

PINNED_WAVE4_SCENARIO_COVERAGE_AUDIT_SHA256 = (
    "42ef513796ed3b9f753e83956d57fdd435655ae8de29065313ba99e9f75b84ca"
)
STATUSES = ("evaluable", "unevaluable", "missing")
COUNT_SEMANTICS = (
    "descriptive_within_single_scenario_only_missing_not_coerced_to_zero_"
    "no_scenario_pooling_no_wilson_intervals"
)
SHARED_SYSTEM_SCENARIO_ID = "shared_system_missing_vs_unevaluable"


def load_fixture_copy() -> dict:
    return copy.deepcopy(load_strict_json(DEFAULT_FIXTURE))


def shared_system_scenario() -> dict:
    """One synthetic system holding one evaluable, one unevaluable and one missing stratum."""
    return {
        "scenario_id": SHARED_SYSTEM_SCENARIO_ID,
        "description": (
            "Synthetic scenario with a single system holding distinct evaluable, "
            "unevaluable and missing strata."
        ),
        "compound_arm": "KT-939_vs_thiamidol_synthetic",
        "records": [
            {
                "record_id": "s4-r0",
                "system": "shared_system",
                "replicate": 0,
                "status": "evaluable",
                "paired_exposure_complete": True,
                "withdrawal_complete": True,
                "readouts": {"total": True, "old_fraction": True, "compound": True},
                "exclusion_reason": None,
            },
            {
                "record_id": "s4-r1",
                "system": "shared_system",
                "replicate": 1,
                "status": "unevaluable",
                "paired_exposure_complete": True,
                "withdrawal_complete": False,
                "readouts": {"total": True, "old_fraction": True, "compound": True},
                "exclusion_reason": "insufficient_post_withdrawal_timepoints",
            },
            {
                "record_id": "s4-r2",
                "system": "shared_system",
                "replicate": 2,
                "status": "missing",
                "paired_exposure_complete": False,
                "withdrawal_complete": False,
                "readouts": {"total": False, "old_fraction": False, "compound": False},
                "exclusion_reason": None,
                "missing_reason": "uncollected_shared_system_stratum",
            },
        ],
    }


class AuditStatusEntryTests(unittest.TestCase):
    def test_audit_status_entries_are_distinct_and_reconcile_to_counts(self):
        audit = audit_strata_file(DEFAULT_FIXTURE)
        for row in audit["per_scenario_counts"]:
            entries = row["status_entries"]
            with self.subTest(scenario=row["scenario_id"]):
                self.assertEqual(set(entries), set(STATUSES))
                for status in STATUSES:
                    self.assertEqual(len(entries[status]), row["counts"][status])
                all_ids = [entry["record_id"]
                           for status in STATUSES for entry in entries[status]]
                self.assertEqual(len(all_ids), len(set(all_ids)),
                                 "a stratum record must appear under exactly one status")
                for entry in entries["unevaluable"]:
                    self.assertTrue(entry["exclusion_reason"])
                    self.assertIs(entry["old_fraction_retained"], True)
                    self.assertNotIn("missing_reason", entry)
                for entry in entries["missing"]:
                    self.assertNotIn("exclusion_reason", entry)
                    self.assertIn("missing_reason", entry)
                self.assertEqual(row["count_semantics"], COUNT_SEMANTICS)

    def test_missing_and_unevaluable_strata_stay_distinct_within_one_system(self):
        fixture = load_fixture_copy()
        fixture["scenarios"].append(shared_system_scenario())
        audit = audit_strata_fixture(fixture)
        row = next(
            row for row in audit["per_scenario_counts"]
            if row["scenario_id"] == SHARED_SYSTEM_SCENARIO_ID
        )
        self.assertEqual(row["counts"]["evaluable"], 1)
        self.assertEqual(row["counts"]["unevaluable"], 1)
        self.assertEqual(row["counts"]["missing"], 1)
        self.assertEqual(row["counts"]["total_strata_records"], 3)
        self.assertEqual(
            [e["record_id"] for e in row["status_entries"]["unevaluable"]], ["s4-r1"])
        self.assertEqual(
            [e["record_id"] for e in row["status_entries"]["missing"]], ["s4-r2"])
        self.assertEqual(
            row["status_entries"]["unevaluable"][0]["exclusion_reason"],
            "insufficient_post_withdrawal_timepoints",
        )
        self.assertEqual(
            row["status_entries"]["missing"][0]["missing_reason"],
            "uncollected_shared_system_stratum",
        )
        # The missing stratum is counted explicitly, not dropped or zeroed.
        self.assertEqual(row["counts"]["missing"], len(row["status_entries"]["missing"]))
        self.assertEqual(
            row["counts"]["evaluable"] + row["counts"]["unevaluable"] + row["counts"]["missing"],
            row["counts"]["total_strata_records"],
        )

    def test_missing_stratum_claiming_readouts_still_fails_closed(self):
        fixture = load_fixture_copy()
        record = fixture["scenarios"][0]["records"][4]
        self.assertEqual(record["status"], "missing")
        record["readouts"]["old_fraction"] = True
        with self.assertRaisesRegex(StrataAuditError, "cannot claim collected readout"):
            audit_strata_fixture(fixture)


class DeskReceiptStatusCarriageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.receipt = build_desk_receipt()
        cls.strata = cls.receipt["descriptive_per_scenario_counts"]["strata_reporting_audit"]
        cls.carriage = cls.strata["status_carriage"]
        cls.rows = {row["scenario_id"]: row for row in cls.carriage["per_scenario"]}
        cls.audit_rows = {row["scenario_id"]: row for row in cls.strata["per_scenario_counts"]}

    def test_carriage_flags_and_count_semantics(self):
        self.assertEqual(self.carriage["statuses"], list(STATUSES))
        for flag in (
            "statuses_distinct",
            "missing_never_coerced_to_zero",
            "unevaluable_keeps_exclusion_reason",
            "unevaluable_keeps_old_fraction",
        ):
            self.assertIs(self.carriage[flag], True, flag)
        self.assertEqual(self.carriage["count_semantics"], COUNT_SEMANTICS)
        for row in self.audit_rows.values():
            self.assertEqual(row["count_semantics"], COUNT_SEMANTICS)

    def test_carriage_matches_embedded_audit_rows(self):
        self.assertEqual(set(self.rows), set(self.audit_rows))
        for scenario_id, row in self.rows.items():
            audit_row = self.audit_rows[scenario_id]
            self.assertEqual(row["total_strata_records"],
                             audit_row["counts"]["total_strata_records"])
            for status in STATUSES:
                self.assertEqual(row["statuses"][status]["count"],
                                 audit_row["counts"][status])
                self.assertEqual(row["statuses"][status]["entries"],
                                 audit_row["status_entries"][status])

    def test_canonical_missing_and_unevaluable_entries_survive_with_reasons(self):
        s1 = self.rows["kt939_thiamidol_ratio_1_50_boundary"]
        self.assertEqual([e["record_id"] for e in s1["statuses"]["missing"]["entries"]],
                         ["s1-d2-r0", "s1-d2-r1"])
        self.assertEqual([e["missing_reason"] for e in s1["statuses"]["missing"]["entries"]],
                         ["uncollected_in_reduced_stratum", "unmeasured_donor_stratum"])
        self.assertEqual([e["record_id"] for e in s1["statuses"]["unevaluable"]["entries"]],
                         ["s1-d1-r1"])
        unevaluable = s1["statuses"]["unevaluable"]["entries"][0]
        self.assertEqual(unevaluable["exclusion_reason"],
                         "insufficient_post_withdrawal_timepoints")
        self.assertIs(unevaluable["old_fraction_retained"], True)

        s2 = self.rows["tpc2_a1_p_ladder_1_05_to_105uM_exploratory"]
        self.assertEqual(
            [e["exclusion_reason"] for e in s2["statuses"]["unevaluable"]["entries"]],
            [
                "solubility_cytotoxicity_gate_trip_at_105uM_exploratory_upper_end",
                "failed_qc_lcms_spike_recovery_out_of_range",
            ],
        )
        self.assertEqual([e["missing_reason"] for e in s2["statuses"]["missing"]["entries"]],
                         ["deferred_pending_solubility_cytotoxicity_gate"])

    def test_missing_is_never_reported_as_unevaluable_or_as_zero(self):
        for scenario_id, row in self.rows.items():
            with self.subTest(scenario=scenario_id):
                missing = row["statuses"]["missing"]
                unevaluable = row["statuses"]["unevaluable"]
                # Explicit, nonzero missing carriage with reasons, no readout claims.
                self.assertGreaterEqual(missing["count"], 1)
                self.assertEqual(missing["count"], len(missing["entries"]))
                for entry in missing["entries"]:
                    self.assertNotIn("exclusion_reason", entry)
                    self.assertNotIn("old_fraction_retained", entry)
                    self.assertIn("missing_reason", entry)
                # Unevaluable entries stay in their own status with reasons and isotope flag.
                self.assertGreaterEqual(unevaluable["count"], 1)
                for entry in unevaluable["entries"]:
                    self.assertTrue(entry["exclusion_reason"])
                    self.assertIs(entry["old_fraction_retained"], True)
                # Counts reconcile; the missing records remain inside the total.
                total = sum(row["statuses"][status]["count"] for status in STATUSES)
                self.assertEqual(total, row["total_strata_records"])
                missing_ids = {e["record_id"] for e in missing["entries"]}
                unevaluable_ids = {e["record_id"] for e in unevaluable["entries"]}
                self.assertFalse(missing_ids & unevaluable_ids)

    def test_receipt_still_carries_consumer_required_shape_and_no_forbidden_keys(self):
        # Mirrors the regen-workbench cross_project_receipts iris adapter requirements.
        rows = self.strata["per_scenario_counts"]
        self.assertTrue(rows)
        seen = set()
        for row in rows:
            self.assertNotIn(row["scenario_id"], seen)
            seen.add(row["scenario_id"])
            self.assertTrue(row["compound_arm"])
            counts = row["counts"]
            self.assertEqual(
                counts["evaluable"] + counts["unevaluable"] + counts["missing"],
                counts["total_strata_records"],
            )
        violations = []
        allowed_flag_keys = {"pooled_statistics_reported", "wilson_intervals_reported"}

        def walk(node, path):
            if isinstance(node, dict):
                for key, child in node.items():
                    if _is_forbidden_key(key) and key not in allowed_flag_keys:
                        violations.append(f"{path}.{key}")
                    walk(child, f"{path}.{key}")
            elif isinstance(node, list):
                for index, child in enumerate(node):
                    walk(child, f"{path}[{index}]")

        walk(json.loads(serialize_receipt(self.receipt)), "$")
        self.assertEqual(violations, [])
        self.assertIs(self.receipt["isotope_readout_mandatory"], True)
        self.assertIs(self.strata["isotope_readout_retained"], True)

    def test_export_is_deterministic_with_carriage(self):
        second = build_desk_receipt()
        self.assertEqual(serialize_receipt(second), serialize_receipt(self.receipt))


class DeskReceiptSharedSystemCarriageTests(unittest.TestCase):
    def test_shared_system_missing_vs_unevaluable_survives_receipt_export(self):
        fixture = load_fixture_copy()
        fixture["scenarios"].append(shared_system_scenario())
        with tempfile.TemporaryDirectory() as tmp:
            fixture_path = Path(tmp) / "shared-system-strata-fixture.json"
            fixture_path.write_text(json.dumps(fixture, indent=2) + "\n", encoding="utf-8")
            receipt = build_desk_receipt(strata_fixture_path=fixture_path)
        strata = receipt["descriptive_per_scenario_counts"]["strata_reporting_audit"]
        self.assertEqual(strata["scenario_count"], 4)
        row = next(
            row for row in strata["status_carriage"]["per_scenario"]
            if row["scenario_id"] == SHARED_SYSTEM_SCENARIO_ID
        )
        self.assertEqual(row["statuses"]["missing"]["count"], 1)
        self.assertEqual(row["statuses"]["unevaluable"]["count"], 1)
        self.assertEqual([e["record_id"] for e in row["statuses"]["missing"]["entries"]],
                         ["s4-r2"])
        self.assertEqual([e["record_id"] for e in row["statuses"]["unevaluable"]["entries"]],
                         ["s4-r1"])
        self.assertEqual(row["statuses"]["missing"]["entries"][0]["missing_reason"],
                         "uncollected_shared_system_stratum")
        self.assertEqual(row["statuses"]["unevaluable"]["entries"][0]["exclusion_reason"],
                         "insufficient_post_withdrawal_timepoints")
        self.assertIs(row["statuses"]["unevaluable"]["entries"][0]["old_fraction_retained"],
                      True)

    def test_receipt_export_fails_closed_when_missing_stratum_claims_readouts(self):
        fixture = load_fixture_copy()
        fixture["scenarios"][0]["records"][4]["readouts"]["total"] = True
        with tempfile.TemporaryDirectory() as tmp:
            fixture_path = Path(tmp) / "broken-strata-fixture.json"
            fixture_path.write_text(json.dumps(fixture), encoding="utf-8")
            with self.assertRaisesRegex(DeskReceiptError, "Strata reporting audit failed"):
                build_desk_receipt(strata_fixture_path=fixture_path)


class Wave4ScenarioCoverageReproducibilityTests(unittest.TestCase):
    def test_wave4_scenario_coverage_audit_reproduces_pinned_sha256(self):
        audit = audit_scenario_coverage_files(DEFAULT_ASSUMPTIONS, DEFAULT_RESULTS)
        payload = serialize_audit(audit).encode("utf-8")
        self.assertEqual(
            hashlib.sha256(payload).hexdigest(),
            PINNED_WAVE4_SCENARIO_COVERAGE_AUDIT_SHA256,
        )


if __name__ == "__main__":
    unittest.main()
