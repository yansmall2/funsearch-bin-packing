"""Regression tests for the public replay, assignment traces and report exports."""
import csv
import json
import shutil
import unittest
import uuid
from unittest.mock import patch

import explain_decisions as decisions
import plot_results as plots
import replay_probe_counts as replay
import reproduce
from funpack.data import load_instances, load_probes
from funpack.programs import BF_CODE, FF_CODE, Program
from funpack.storage import digest, read_json, write_json
from results import EVIDENCE, ROOT


class ReproductionTests(unittest.TestCase):
    """Check the archived proposal streams, decision examples and report figures offline."""
    def setUp(self):
        """Create an isolated output directory and register cleanup for this test."""
        # Inherit the workspace ACLs on Windows. Each test owns only its UUID directory.
        root = (ROOT / ".test-tmp").resolve()
        self.temp = root / ("final-" + uuid.uuid4().hex)
        self.temp.mkdir(parents=True)
        self.addCleanup(self.clean, root)

    def clean(self, root):
        """Remove only the test directory after checking its parent and symlink status."""
        if self.temp.is_symlink() or self.temp.resolve().parent != root:
            raise RuntimeError("unexpected temporary path")
        shutil.rmtree(self.temp)

    def test_stream_hashes_and_corruption(self):
        """Check all six streams and reject changes to proposal order."""
        search = load_instances(ROOT / "data/search.json")
        probes = load_probes(ROOT / "data/probes.json")
        path = EVIDENCE / "probe-streams.json"
        streams = replay.load_streams(path, search, probes)
        self.assertEqual(set(streams), set(replay.RUNS))
        self.assertEqual(sum(len(s[0]) for s in streams.values()), 1200)
        damaged = read_json(path)
        damaged["streams"][0]["program_indices"].reverse()
        write_json(self.temp / "bad.json", damaged)
        with self.assertRaisesRegex(ValueError, "stream checksum"):
            replay.load_streams(self.temp / "bad.json", search, probes)

    def test_replay_guard_cache_and_repeated_skips(self):
        """Verify that BF matches are scored and that repeated skips stay out of the text cache."""
        probes = load_probes(ROOT / "data/probes.json")
        instances = [{"items": [6, 7, 3, 4], "capacity": 10}]
        config = {"seed": 101, "evaluation_timeout_seconds": 30, "audit_rate": 0}
        sources = [FF_CODE, FF_CODE + "\n", FF_CODE + "\n", BF_CODE + "\n"]
        _, oracle, _, off = replay.replay(sources, instances, probes, config, 0)
        self.assertEqual(off, ["text_cache_hit", "evaluated", "text_cache_hit", "evaluated"])
        for count in (32, 128):
            metrics, cache, skipped, statuses = replay.replay(sources, instances, probes, config, count)
            self.assertEqual(statuses, ["text_cache_hit", "behavior_skip", "behavior_skip", "evaluated"])
            self.assertEqual(metrics["bf_protected_full_evaluations"], 1)
            self.assertNotIn(sources[1], cache)
            self.assertEqual(replay.compare_skips(skipped, oracle)["tied"], 2)

    def test_local_log_loader_preserves_order_and_checks_prompts(self):
        """Use the original log format without requiring private run directories."""
        folder = self.temp / "C_seed101"
        folder.mkdir()
        search = load_instances(ROOT / "data/search.json")
        probes = load_probes(ROOT / "data/probes.json")
        config = dict(arm="C", seed=101, calls=200, audit_rate=.1,
                      collision_policy=replay.BF_PROTECTED, evaluation_timeout_seconds=30)
        write_json(folder / "final_info.json", dict(config=config, search_hash=digest(search),
                   probe_hash=digest(probes), metrics={}, best_search_mean_bins=1))
        sources = [BF_CODE, FF_CODE] * 100
        events = [dict(request_index=i, response={"model": "deepseek-flash"},
                       parsed={"code": code}, status="text_cache_hit",
                       messages=[i], messages_hash=digest([i])) for i, code in enumerate(sources, 1)]
        path = folder / "events.jsonl"
        path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
        self.assertEqual(replay.load_logs(self.temp, "C", 101, search, probes)[0], sources)
        events[0]["messages"] = [0]
        path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "prompt metadata"):
            replay.load_logs(self.temp, "C", 101, search, probes)

    def test_replay_rejects_inconsistent_recorded_decision(self):
        """Reject an archived decision that disagrees with the replay."""
        stream = ([BF_CODE], {"seed": 101, "evaluation_timeout_seconds": 30},
                  ["evaluated"], {}, 0)
        with patch.object(replay, "load_instances", return_value=[{"items": [1], "capacity": 2}]):
            with self.assertRaisesRegex(ValueError, "recorded decisions"):
                replay.run_pair(("C", 101, None, stream))

    def test_ablation_summary(self):
        """Check attempts, skips, missed improvements and losses under all three policies."""
        rows = replay.summarize(read_json(EVIDENCE / "probe-count-replay.json")["runs"])
        self.assertEqual([(r["full_attempts"], r["skips"], r["better_skips"], r["worse_runs"])
                          for r in rows], [(999, 0, 0, 0), (899, 113, 17, 1), (897, 116, 22, 2)])

    def test_trace_denominators_and_request_partition(self):
        """Check BF trace fractions and account for every request exactly once."""
        rows = decisions.search_traces(ROOT / "data")
        self.assertEqual([(r["bf_trace"], r["measured"]) for r in rows],
                         [(108, 151), (82, 148), (119, 133), (57, 149),
                          (263, 508), (180, 537), (159, 382), (143, 509)])
        for r in rows:
            self.assertEqual(r["text_cache_hit"] + r["behavior_skip"] + r["candidate_error"]
                             + r["bf_trace"] + r["other_trace"], 3 * r["budget"])

    def test_assignment_replay(self):
        """Locate the first FF and BF disagreement on a four-item example."""
        case = {"items": [6, 7, 3, 4], "capacity": 10}
        self.assertIsNone(decisions.first_difference(case, Program(BF_CODE)))
        diff = decisions.first_difference(case, Program(FF_CODE))
        self.assertEqual((diff["position"], diff["bf_after"], diff["rule_after"], diff["delta"]),
                         (3, 0, 1, 1))

    def test_validation_examples(self):
        """Verify the first differing decision and the bin savings of both D rules."""
        rows = list(decisions.cases(ROOT / "data"))
        self.assertEqual([(r["arm"], r["seed"]) for r in rows if r["budget"] == 200],
                         [("D", 101), ("D", 202)])
        for r in rows:
            if r["budget"] == 200:
                self.assertTrue(r["bf_match"])
                self.assertEqual((r["instance"], r["position"], r["item"], r["delta"]),
                                 ("validation_009", 7, 21, -1))
                self.assertLess(r["bf_after"], r["min_future"])
                self.assertEqual(r["rule_after"], 20)

    @unittest.skipUnless((ROOT / "data_with_or3/heldout/or3.json").exists(), "optional OR3 data absent")
    def test_or3_examples(self):
        """Check the two OR3 decision examples when the optional data are present."""
        rows = list(decisions.cases(ROOT / "data_with_or3"))
        self.assertEqual([(r["instance"], r["position"], r["item"], r["delta"])
                          for r in rows if r["budget"] == 60],
                         [("u500_00", 22, 33, -2), ("u500_06", 9, 30, 3)])

    def test_tables_and_rendering(self):
        """Verify the exported bin differences and the PDF and PNG figure formats."""
        runs = [dict(arm="A", seed=i, prefix=(3, 4, 1), search=2, validation=4,
                     winner={"index": 2}) for i in range(3)]
        data = plots.tables(runs)
        self.assertTrue(all(r["search_improved"] and not r["validation_improved"]
                            for r in data["budget"]))
        plots.export(self.temp, data)
        with (self.temp / "final60.csv").open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 24)
        b = [r for r in rows if r["arm"] == "B" and r["split"] == "test"]
        self.assertEqual([int(r["delta"]) for r in b], [-8, 0, -4])
        self.assertTrue(all(float(r["group_mean_delta"]) == -4 for r in b))
        for name in ("fig1_budget_and_test", "fig2_screening_and_equivalence"):
            self.assertTrue((self.temp / (name + ".pdf")).read_bytes().startswith(b"%PDF"))
            self.assertTrue((self.temp / (name + ".png")).read_bytes().startswith(b"\x89PNG"))

    def test_reproduction_stops_at_failed_protocol(self):
        """Ensure a failed protocol check prevents any study evaluation."""
        with patch.object(reproduce.subprocess, "run", side_effect=RuntimeError("check failed")), \
                patch.object(reproduce.results, "study") as study:
            with self.assertRaisesRegex(RuntimeError, "check failed"):
                reproduce.reproduce(self.temp)
            study.assert_not_called()


if __name__ == "__main__":
    unittest.main()
