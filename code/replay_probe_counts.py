"""Replay six saved DeepSeek streams with no screen, 32 probes and 128 probes."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import json
from pathlib import Path
import random
import subprocess
import sys
import time

from funpack.data import _generate_probes, load_instances, load_probes
from funpack.packing import evaluate
from funpack.programs import BF_CODE, FF_CODE, Program
from funpack.screening import BF_PROTECTED, BehavioralScreen
from funpack.storage import digest, read_json, write_json

ROOT = Path(__file__).resolve().parent
RUNS = [(arm, seed) for arm in "CD" for seed in (101, 202, 303)]
CANDIDATE_ERRORS = (ValueError, ArithmeticError, TypeError, RuntimeError)
MATCHED_METRICS = (
    "candidate_full_evaluations", "successful_candidate_evaluations",
    "text_cache_hits", "behavior_skips", "audits", "audit_count_mismatches",
    "audit_trace_mismatches", "bf_protected_full_evaluations",
    "collision_bypass_full_evaluations", "disabled_fingerprints", "invalid_candidates",
)


class PrefixScreen(BehavioralScreen):
    """Use the published 32-state prefix as the complete fingerprint."""

    def __init__(self, probes):
        """Validate the 128 frozen states, then keep only the published 32-state prefix.

        The inherited two-stage lookup therefore fingerprints states[:32] as
        the prefix and states[32:], which is now empty, as the tail, so the
        prefix alone acts as the complete fingerprint.
        """
        super().__init__(probes, collision_policy=BF_PROTECTED)
        self.states = probes[:32]

    def disable(self, prefix, tail):
        """Disable the (prefix, empty tail) key that the base class would reject.

        The inherited disable() insists on a complete 32+96 fingerprint; this
        screen has no second stage, so the key is recorded directly. Returns
        True only when the key was not already disabled.
        """
        key = (prefix, tail)
        added = key not in self.disabled_fingerprints
        self.disabled_fingerprints.add(key)
        return added


def full_evaluation(program, instances, timeout):
    """Pack one program on the search split under a per-candidate time budget.

    The deadline is re-checked after evaluation so a final scoring call that
    overshoots still raises instead of being reported as a normal outcome.
    """
    deadline = time.perf_counter() + timeout

    def bounded(item, bins):
        """Score wrapper that aborts once the time budget is spent."""
        if time.perf_counter() > deadline:
            raise RuntimeError("full evaluation time budget exceeded")
        return program(item, bins)

    outcome = evaluate(bounded, instances)
    if time.perf_counter() > deadline:
        raise RuntimeError("full evaluation time budget exceeded")
    return outcome


def replay(sources, instances, probes, config, count):
    """Time each policy independently. The oracle never enters the screen's cache."""
    start = time.process_time()
    if count == 32:
        screen = PrefixScreen(probes)
    elif count == 128:
        screen = BehavioralScreen(probes, collision_policy=BF_PROTECTED)
    else:
        screen = None
    rng = random.Random(config["seed"] + 1_000_003)
    metrics = Counter(dict.fromkeys(MATCHED_METRICS, 0))
    cache, skipped, decisions = {}, [], []

    def record(code, program, label):
        """Fully evaluate one program, label the outcome, and cache it by source text."""
        outcome = {"id": label, **full_evaluation(
            program, instances, config["evaluation_timeout_seconds"])}
        cache[code] = outcome
        return outcome

    for label, code in (("seed_ff", FF_CODE), ("seed_bf", BF_CODE)):
        program = Program(code)
        outcome = record(code, program, label)
        if screen:
            screen.register(program, outcome)

    for index, code in enumerate(sources, 1):
        if code in cache:
            metrics["text_cache_hits"] += 1
            decisions.append("text_cache_hit")
            continue
        prefix = tail = representative = None
        audited = False
        try:
            program = Program(code)
            if screen:
                try:
                    representative, prefix, tail = screen.probe(program)
                except CANDIDATE_ERRORS:
                    representative, prefix, tail = None, None, None
                metrics["bf_protected_full_evaluations"] += int(screen.protects_bf(prefix, tail))
                metrics["collision_bypass_full_evaluations"] += int(screen.is_disabled(prefix, tail))
            if representative is not None:
                audited = rng.random() < config["audit_rate"]
                if not audited:
                    skipped.append((code, representative))
                    metrics["behavior_skips"] += 1
                    decisions.append("behavior_skip")
                    continue
            metrics["audits"] += int(audited)
            metrics["candidate_full_evaluations"] += 1
            outcome = record(code, program, f"candidate_{index:06d}")
            metrics["successful_candidate_evaluations"] += 1
            status = "audit_evaluated" if audited else "evaluated"
            if audited:
                count_difference = outcome["counts"] != representative["counts"]
                trace_difference = outcome["trace_hashes"] != representative["trace_hashes"]
                metrics["audit_count_mismatches"] += int(count_difference)
                metrics["audit_trace_mismatches"] += int(trace_difference)
                if count_difference or trace_difference:
                    metrics["disabled_fingerprints"] += int(screen.disable(prefix, tail))
            if screen:
                try:
                    screen.register(program, outcome, prefix, tail)
                except CANDIDATE_ERRORS:
                    status += "_probe_registration_error"
            decisions.append(status)
        except CANDIDATE_ERRORS:
            metrics["invalid_candidates"] += 1
            decisions.append("audit_evaluation_error" if audited else "candidate_error")
    elapsed = time.process_time() - start
    metrics.update({"best_search_mean_bins": min(row["mean_bins"] for row in cache.values())})
    return dict(metrics, policy_cpu_seconds=round(elapsed, 3)), cache, skipped, decisions


def compare_skips(skipped, oracle):
    """Score what each behaviour skip would have produced, using the unscreened oracle.

    For every skipped source and the representative it collided with, the
    oracle's full packing decides whether the skip lost an improvement
    (fewer total bins), kept a tie or hid a worse candidate; sources the
    oracle could not evaluate are counted separately, and count and trace
    mismatches against the representative are recorded as well.
    """
    counts = Counter(dict.fromkeys(("better", "tied", "worse", "unscorable", "count_mismatch",
                                    "trace_mismatch"), 0))
    for source, representative in skipped:
        if source not in oracle:
            counts["unscorable"] += 1
            continue
        outcome = oracle[source]
        delta = sum(outcome["counts"]) - sum(representative["counts"])
        counts["better" if delta < 0 else "worse" if delta > 0 else "tied"] += 1
        counts["count_mismatch"] += int(outcome["counts"] != representative["counts"])
        counts["trace_mismatch"] += int(outcome["trace_hashes"] != representative["trace_hashes"])
    return dict(counts)


def load_logs(study_dir, arm, seed, instances, probes):
    """Check local event metadata before extracting the ordered source list."""
    name = f"{arm}_seed{seed}"
    folder = study_dir / name
    original = read_json(folder / "final_info.json")
    config = original["config"]
    with (folder / "events.jsonl").open(encoding="utf-8-sig") as stream:
        events = [json.loads(line) for line in stream]
    if (config["calls"] != 200 or config["seed"] != seed or config["arm"] != arm
            or config["collision_policy"] != BF_PROTECTED or config["audit_rate"] != 0.1
            or original["search_hash"] != digest(instances) or original["probe_hash"] != digest(probes)
            or [event["request_index"] for event in events] != list(range(1, 201))):
        raise ValueError(f"{name} does not match the frozen 200-step run")
    if any(event["response"]["model"] != "deepseek-flash"
           or digest(event["messages"]) != event["messages_hash"] for event in events):
        raise ValueError(f"{name} has inconsistent generator or prompt metadata")
    sources = [event["parsed"]["code"] for event in events]
    return (sources, config, [event["status"] for event in events],
            original["metrics"], original["best_search_mean_bins"])


def load_streams(path, instances, probes):
    """Expand the shared source table and check each stream against the published replay."""
    archive = read_json(path)
    reference = read_json(ROOT / "evidence/probe-count-replay.json")
    hashes = {(r["arm"], r["seed"]): r["stream_sha256"] for r in reference["runs"]}
    if (archive["kind"] != "probe_ablation_streams" or archive["schema_version"] != 1
            or archive["model"] != "deepseek-flash" or archive["search_sha256"] != digest(instances)
            or archive["probe_sha256"] != digest(probes)):
        raise ValueError("stream metadata or data checksum mismatch")
    programs = archive["programs"]
    streams = {}
    for row in archive["streams"]:
        key = row["arm"], row["seed"]
        config = row["config"]
        indices = row["program_indices"]
        if (key not in RUNS or key in streams or key != (config["arm"], config["seed"])
                or config["calls"] != 200 or len(indices) != config["calls"]
                or config["collision_policy"] != BF_PROTECTED or config["audit_rate"] != 0.1
                or config["evaluation_timeout_seconds"] != 30
                or len(row["recorded_128_statuses"]) != len(indices)
                or any(type(i) is not int or not 0 <= i < len(programs) for i in indices)):
            raise ValueError(f"invalid stream or configuration for {key}")
        sources = [programs[i] for i in indices]
        if digest(sources) != row["stream_sha256"] or row["stream_sha256"] != hashes[key]:
            raise ValueError(f"stream checksum mismatch for {key}")
        streams[key] = (sources, config, row["recorded_128_statuses"],
                        row["recorded_128_metrics"], row["recorded_128_best_search_mean_bins"])
    if set(streams) != set(RUNS):
        raise ValueError("incomplete stream archive")
    return streams


def run_pair(job):
    """Replay each policy from fresh state, checking the full 128-probe decision sequence."""
    arm, seed, study_dir, stream = job
    name = f"{arm}_seed{seed}"
    instances = load_instances(ROOT / "data/search.json")
    probes = load_probes(ROOT / "data/probes.json")
    if study_dir is not None:
        stream = load_logs(Path(study_dir), arm, seed, instances, probes)
    sources, config, statuses, expected, best = stream
    if any(not source for source in sources):
        raise ValueError(f"{name} is missing an extracted program")

    off, oracle, _, _ = replay(sources, instances, probes, config, 0)
    modes = {"off": off}
    for count in (32, 128):
        metrics, _, skipped, decisions = replay(sources, instances, probes, config, count)
        if count == 128:
            if (decisions != statuses or any(metrics[key] != expected[key] for key in MATCHED_METRICS)
                    or metrics["best_search_mean_bins"] != best):
                raise ValueError(f"{name} 128-state replay differs from the recorded decisions")
        metrics["skip_outcomes"] = compare_skips(skipped, oracle)
        modes[str(count)] = metrics
    return {"arm": arm, "seed": seed, "requests": len(sources), "stream_sha256": digest(sources),
            "modes": modes}


def summarize(runs):
    """Count proposal events separately from runs whose best score deteriorated."""
    rows = []
    for mode in ("off", "32", "128"):
        metrics = [r["modes"][mode] for r in runs]
        rows.append({
            "screen": mode,
            "requests": sum(r["requests"] for r in runs),
            "full_attempts": sum(m["candidate_full_evaluations"] for m in metrics),
            "skips": sum(m["behavior_skips"] for m in metrics),
            "better_skips": sum(m.get("skip_outcomes", {}).get("better", 0) for m in metrics),
            "worse_runs": sum(r["modes"][mode]["best_search_mean_bins"] >
                              r["modes"]["off"]["best_search_mean_bins"] for r in runs),
            "runs": len(runs),
        })
    return rows


def replay_worker(job):
    """Run one stream in its own interpreter without requiring named pipes on Windows."""
    process = subprocess.run(
        [sys.executable, "-B", "-c",
         "import json, sys, replay_probe_counts as replay; "
         "print(json.dumps(replay.run_pair(json.load(sys.stdin))))"],
        cwd=ROOT, input=json.dumps(job), text=True, stdout=subprocess.PIPE, check=True)
    return json.loads(process.stdout)


def main():
    """Check the probe construction and write a new replay file after all runs pass."""
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--study-dir", type=Path, help="local directory with run_200 logs")
    source.add_argument("--streams", type=Path, default=ROOT / "evidence/probe-streams.json",
                        help="public proposal archive (default: evidence/probe-streams.json)")
    parser.add_argument("--out", type=Path, default=ROOT / "outputs/probe-count-replay.json")
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=4)
    args = parser.parse_args()
    if args.out.exists():
        parser.error("choose a new output file")
    print("Comparing compute and skipped decisions on 1,200 saved proposals. No API or final-test data.", flush=True)
    development = load_instances(ROOT / "data/development.json")
    start = time.process_time()
    probe_hash = digest(_generate_probes(development)["states"])
    probe_setup = round(time.process_time() - start, 3)
    if probe_hash != digest(load_probes(ROOT / "data/probes.json")):
        raise ValueError("probe reconstruction mismatch")
    streams = {} if args.study_dir else load_streams(
        args.streams, load_instances(ROOT / "data/search.json"), load_probes(ROOT / "data/probes.json"))
    directory = str(args.study_dir.resolve()) if args.study_dir else None
    jobs = [(arm, seed, directory, streams.get((arm, seed))) for arm, seed in RUNS]
    # Threads only coordinate child processes. Each policy measures its own process CPU time.
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        runs = []
        for row in pool.map(run_pair if args.workers == 1 else replay_worker, jobs):
            runs.append(row)
            counts = [row["modes"][mode]["candidate_full_evaluations"] for mode in ("off", "32", "128")]
            print(f"{row['arm']}/{row['seed']} verified. Full evaluations (off / 32 / 128): {counts}",
                  flush=True)
    result = {
        "scope": "Fixed proposal streams from C and D. Search sequences only.",
        "api_requests": 0,
        "search_sha256": digest(load_instances(ROOT / "data/search.json")),
        "probe_sha256": probe_hash,
        "shared_128_probe_setup_cpu_seconds": probe_setup,
        "timing": "CPU time per replay, including baseline fits, screening and audits. "
                  "Probe construction (shown separately), model generation, post-hoc oracle comparison, "
                  "and validation are outside this timing.",
        "skips": "Event counts, including repeated skips of the same program. "
                 "Better means fewer total search bins than the representative.",
        "reproduced_128_statuses": True,
        "python": sys.version.split()[0],
        "runs": runs,
    }
    result["summary"] = summarize(runs)
    for row in result["summary"]:
        print("{screen}: full {full_attempts}, skips {skips}, better skips {better_skips}, "
              "worse best {worse_runs}/{runs}".format(**row))
    write_json(args.out, result)


if __name__ == "__main__":
    main()
