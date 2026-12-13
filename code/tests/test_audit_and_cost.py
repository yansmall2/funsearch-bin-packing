"""Unit checks for the offline audit summary and the cost/timing report.

Every case runs on hand-built in-memory fixtures with the JSON readers patched
out, so the accounting rules (audit denominators, unknown-versus-zero setup,
original-versus-legacy timing) are checked without reading any study,
held-out or API data.
"""
import unittest
from pathlib import Path
from unittest.mock import patch

from audit_and_cost import analyze, audit_events, ratio
from funpack.storage import digest


class AuditSummaryTests(unittest.TestCase):
    """Audit aggregation must separate real disagreements from failed audits.

    A passing run shows that disagreement rates use completed audits only,
    that a failed audit is counted but never compared, and that an audit whose
    representative was never measured is an error rather than a fabricated
    comparison.
    """

    def test_no_audit_has_no_rate(self):
        """An empty audit sample reports no rate instead of a fabricated zero."""
        summary = audit_events([], [], ["one"])
        self.assertEqual(summary["audits_attempted"], 0)
        self.assertIsNone(summary["quality_disagreement_rate_completed"])
        self.assertIsNone(ratio(0, 0))

    def test_quality_delta_trace_and_errors_are_separate(self):
        """One completed audit and one failed audit stay in separate denominators.

        The failed audit counts toward attempts and errors (error rate 0.5)
        without entering the completed-only disagreement rate (1.0), and the
        per-instance deltas are candidate minus representative (-1, 0, +1), so
        one better, one equal and one worse instance are reported.
        """
        representative = {"id": "ref", "counts": [4, 5, 7], "trace_hashes": ["x", "y", "z"]}
        event = {"request_index": 1, "audited": True, "status": "audit_evaluated",
                 "representative": "ref", "result": {"counts": [3, 5, 8], "trace_hashes": ["a", "y", "b"]}}
        error = {"request_index": 2, "audited": True, "status": "audit_evaluation_error", "error": "timeout"}
        summary = audit_events([event, error], [representative], ["one", "two", "three"])
        self.assertEqual((summary["audits_attempted"], summary["audits_completed"], summary["audit_errors"]), (2, 1, 1))
        self.assertEqual(summary["quality_disagreement_rate_completed"], 1)
        self.assertEqual(summary["audit_error_rate_attempted"], .5)
        detail = summary["details"][0]
        self.assertEqual([r["delta_bins_candidate_minus_representative"] for r in detail["instances"]], [-1, 0, 1])
        self.assertEqual((detail["candidate_better_instances"], detail["equal_bin_instances"], detail["candidate_worse_instances"]), (1, 1, 1))

    def test_missing_representative_does_not_fabricate_comparison(self):
        """An audit naming a representative that was never measured must raise."""
        event = {"request_index": 1, "audited": True, "status": "audit_evaluated", "representative": "missing", "result": {}}
        with self.assertRaises(ValueError):
            audit_events([event], [], ["one"])


class TimingSummaryTests(unittest.TestCase):
    """Tiny in-memory records check accounting without reading any data files."""

    def summarize(self, *, original=False, remeasurement=False, complete=True):
        """Build one synthetic study and run analyze() against patched readers.

        original adds the in-run timing block, remeasurement supplies a fresh
        probe timing, and complete drops the last run. Returns the report and
        the study dict; the patched reader serves only study.json and
        selection.json, so any other JSON read fails the test.
        """
        instances = [{"id": "one", "capacity": 10, "items": [6, 4]}]
        study = {"phase": "formal" if original else "pilot", "search_hash": digest(instances),
                 "probe_hash": "frozen_probe", "arguments": {"arms": list("ABCD"), "seeds": [11]},
                 "runs": []}
        if original:
            study["timing"] = {"setup_seconds": 8, "probe_construction_seconds": 4,
                               "common_setup_seconds": 4, "allocation_rule": "common/4; probes/2",
                               "scope": "test fixture timing scope", "baseline_report_seconds": 3,
                               "study_elapsed_seconds": 51}
        for arm in "ABCD":
            row = {"run": arm + "_seed11", "arm": arm, "seed": 11,
                   "termination": "request_budget_completed",
                   "metrics": {"audits": 0, "search_total_seconds": 7, "screening_seconds": .1,
                               "evaluation_seconds": 2, "generation_seconds": 4,
                               "estimated_cost_reported": .01, "unknown_cost_requests": 0}}
            if original:
                probe_share = 2 if arm in "CD" else 0
                row["timing"] = {"pipeline_seconds": 9, "common_setup_share_seconds": 1,
                                 "probe_construction_share_seconds": probe_share,
                                 "inclusive_search_seconds": 10 + probe_share}
            study["runs"].append(row)
        if not complete:
            study["runs"].pop()
        measurement = ({"probe_hash": "frozen_probe", "median_seconds": 1000,
                        "kind": "remeasurement_not_original_setup_time"} if remeasurement else None)

        def fake_read(path):
            """Serve the synthetic study/selection and reject any other JSON read."""
            if Path(path).name == "study.json":
                return study
            if Path(path).name == "selection.json":
                return {"seconds": 1}
            raise AssertionError("Unexpected JSON read: " + str(path))

        with (patch("audit_and_cost.read_json", side_effect=fake_read),
              patch("audit_and_cost.load_instances", return_value=instances) as loader,
              patch("audit_and_cost.Path.read_text", return_value="")):
            report = analyze("synthetic-study", "synthetic-data", measurement)
        loader.assert_called_once_with(Path("synthetic-data") / "search.json")
        return report, study

    def test_original_timing_never_adds_remeasurement_or_selection_twice(self):
        """Original in-run timing is reported as measured; nothing is added to it.

        C keeps its recorded pipeline (9 s) and inclusive total (12 s, already
        containing its 2 s probe share) while A keeps 10 s. The fresh 1000 s
        probe measurement appears only as a separate reconstruction share of
        500 s, the legacy estimate stays absent, and no held-out data is read.
        """
        report, study = self.summarize(original=True, remeasurement=True)
        self.assertEqual(report["original_study_timing"], study["timing"])
        self.assertIn("formal", report["scope"])
        costs = {r["arm"]: r["cost"] for r in report["runs"]}
        self.assertEqual(costs["C"]["pipeline_seconds"], 9)
        self.assertEqual(costs["C"]["inclusive_search_seconds"], 12)
        self.assertEqual(costs["A"]["inclusive_search_seconds"], 10)
        self.assertEqual(costs["C"]["probe_construction_share_seconds"], 2)
        self.assertEqual(costs["C"]["probe_reconstruction_share_seconds"], 500)
        self.assertTrue(all(c["search_selection_setup_estimate_seconds"] is None for c in costs.values()))
        self.assertFalse(report["heldout_loaded"])

    def test_legacy_missing_probe_setup_remains_unknown(self):
        """With no original timing and no remeasurement, screening setup stays unknown.

        Arm A has no screening setup, so its legacy estimate is search plus
        selection (8 s); arm C's missing probe setup is reported as unknown
        rather than zero, and no arm claims an inclusive total.
        """
        report, _ = self.summarize()
        self.assertIsNone(report["original_study_timing"])
        costs = {r["arm"]: r["cost"] for r in report["runs"]}
        self.assertEqual(costs["A"]["search_selection_setup_estimate_seconds"], 8)
        self.assertIsNone(costs["C"]["search_selection_setup_estimate_seconds"])
        self.assertIsNone(costs["C"]["probe_construction_share_seconds"])
        self.assertTrue(all(c["inclusive_search_seconds"] is None for c in costs.values()))

    def test_legacy_remeasurement_is_estimate_not_original_measurement(self):
        """A fresh probe measurement may fill the legacy estimate and nothing else.

        C's estimate becomes search 7 + selection 1 + half of the 1000 s probe
        median (508 s), A stays at 8 s, and C still reports no original
        inclusive total and no original probe share.
        """
        report, _ = self.summarize(remeasurement=True)
        costs = {r["arm"]: r["cost"] for r in report["runs"]}
        self.assertEqual(costs["C"]["search_selection_setup_estimate_seconds"], 508)
        self.assertEqual(costs["A"]["search_selection_setup_estimate_seconds"], 8)
        self.assertIsNone(costs["C"]["inclusive_search_seconds"])
        self.assertIsNone(costs["C"]["probe_construction_share_seconds"])

    def test_incomplete_legacy_study_does_not_invent_setup_allocation(self):
        """An unbalanced study must not apportion setup across its screened runs.

        With one run missing the report is not a complete balanced study, so
        arm C receives neither a probe reconstruction share nor a legacy
        setup estimate.
        """
        report, _ = self.summarize(remeasurement=True, complete=False)
        self.assertFalse(report["complete_balanced_study"])
        c_run = next(r for r in report["runs"] if r["arm"] == "C")
        self.assertIsNone(c_run["cost"]["probe_reconstruction_share_seconds"])
        self.assertIsNone(c_run["cost"]["search_selection_setup_estimate_seconds"])
