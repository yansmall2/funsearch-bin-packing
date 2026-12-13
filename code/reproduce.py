"""Verify both public studies, explain their decisions, export the figures and run tests."""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys
import time

import results
from explain_decisions import explain
from funpack.data import load_instances, load_probes
from funpack.storage import read_json
from plot_results import export, tables
from replay_probe_counts import load_streams
from results import EVIDENCE, ROOT


def reproduce(out_dir):
    """Stop on the first failed check. No model requests or new study claims are made."""
    started = time.perf_counter()

    def run(*args):
        """Run a verification step with the current interpreter and stop on the first failure."""
        print("Running", *args, flush=True)
        subprocess.run([sys.executable, "-B", *args], cwd=ROOT, check=True)

    run("scripts/run_study.py", "check")
    results.study(60, False)
    long_runs = results.study(200, False)
    results.final60(None)
    optional = ROOT / "data_with_or3"
    if optional.is_dir():
        print("Repacking both final splits from data_with_or3", flush=True)
        results.final60(optional)
    else:
        print("No data_with_or3 directory. Verified archived final results only.")

    # Check all source streams here. The much longer three-policy replay has its own CLI.
    streams = load_streams(EVIDENCE / "probe-streams.json", load_instances(ROOT / "data/search.json"),
                           load_probes(ROOT / "data/probes.json"))
    archive = read_json(EVIDENCE / "search-200.json")
    for row in archive["runs"]:
        if row["arm"] in "CD":
            statuses = [archive["status_values"][event[2]] for event in row["events"]]
            if statuses != streams[row["arm"], row["seed"]][2]:
                raise ValueError("recorded screening decisions differ between archives")
    traces = explain(optional if optional.is_dir() else ROOT / "data")
    data = tables(long_runs, traces)
    for row in data["screening"]:
        print("Archived {screen}: {full_attempts} attempts, {skips} skips, {better_skips} better, "
              "{worse_runs}/{runs} worse runs".format(**row))
    export(out_dir, data)
    run("-m", "unittest", "discover", "-s", "tests", "-q")
    print(f"Reproduction complete in {time.perf_counter() - started:.1f} seconds.")


def main():
    """Place derived tables and figures under outputs unless a different path is given."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "outputs")
    reproduce(parser.parse_args().out_dir)


if __name__ == "__main__":
    main()
