"""Compare complete search traces with Best Fit and replay selected bin choices."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from funpack.data import load_instances, load_probes
from funpack.packing import evaluate, pack
from funpack.programs import BF_CODE, FF_CODE, Program
from funpack.screening import fingerprint
from funpack.storage import digest, read_json
from results import EVIDENCE, ROOT


def trace_summary(study, bf_digest):
    """Partition requests once. Only successful measurements enter the trace fraction."""
    groups = defaultdict(Counter)
    for run in study["runs"]:
        group = groups[run["arm"]]
        if len(run["events"]) != study["budget"]:
            raise ValueError("incomplete request stream")
        for event in run["events"]:
            status = study["status_values"][event[2]]
            measurement = event[3]
            if status in ("evaluated", "audit_evaluated"):
                # The last field hashes the ordered list of per-instance assignment hashes.
                key = "bf_trace" if measurement[2] == bf_digest else "other_trace"
            elif status in ("text_cache_hit", "behavior_skip", "candidate_error"):
                if measurement is not None:
                    raise ValueError("unexpected measurement for " + status)
                key = status
            else:
                raise ValueError("unknown status " + status)
            group[key] += 1
    rows = []
    for arm, counts in sorted(groups.items()):
        measured = counts["bf_trace"] + counts["other_trace"]
        rows.append(dict(budget=study["budget"], arm=arm, requests=counts.total(),
                         text_cache_hit=counts["text_cache_hit"], behavior_skip=counts["behavior_skip"],
                         candidate_error=counts["candidate_error"], bf_trace=counts["bf_trace"],
                         other_trace=counts["other_trace"], measured=measured,
                         bf_fraction=counts["bf_trace"] / measured if measured else None))
    return rows


def search_traces(data_dir):
    """Compute the baseline on the same ordered search instances used by both archives."""
    search = load_instances(data_dir / "search.json")
    baseline = digest(evaluate(Program(BF_CODE), search)["trace_hashes"])
    rows = []
    for budget in (60, 200):
        protocol = read_json(EVIDENCE / f"protocol-{budget}.json")
        if digest(search) != protocol["data_hashes"]["search"]:
            raise ValueError("search data differ from the protocol")
        rows.extend(trace_summary(read_json(EVIDENCE / f"search-{budget}.json"), baseline))
    return rows


def first_difference(case, program):
    """Find the first distinct bin ID and reconstruct both residuals from the shared prefix."""
    items, capacity = case["items"], case["capacity"]
    bf = pack(items, capacity, Program(BF_CODE), trace=True)
    rule = pack(items, capacity, program, trace=True)
    remaining = []
    for step, (item, left, right) in enumerate(zip(items, bf["assignments"], rule["assignments"], strict=True)):
        if left != right:
            return dict(position=step + 1, item=item, bf_before=remaining[left],
                        bf_after=remaining[left] - item, rule_before=remaining[right],
                        rule_after=remaining[right] - item, bf_bins=bf["bins_used"],
                        rule_bins=rule["bins_used"], delta=rule["bins_used"] - bf["bins_used"],
                        min_future=min(items[step + 1:], default=None))
        if left == len(remaining):
            remaining.append(capacity)
        remaining[left] -= item
    return None


def witness(study, run, case, probes, expected_bins, expected_bf):
    """Check the selected source and both final counts before interpreting a decision."""
    index = run["winner"]
    code = ({-1: FF_CODE, -2: BF_CODE}[index] if index < 0 else
            study["programs"][run["events"][index - 1][3][0]])
    if digest(code) != run["winner_hash"]:
        raise ValueError("selected source differs")
    program = Program(code)
    choice = first_difference(case, program)
    if not choice or (choice["rule_bins"], choice["bf_bins"]) != (expected_bins, expected_bf):
        raise ValueError("decision replay differs from the archived counts")
    matches = fingerprint(program, probes) == fingerprint(Program(BF_CODE), probes)
    return dict(budget=study["budget"], arm=run["arm"], seed=run["seed"], winner=index,
                instance=case["id"], probes=len(probes), bf_match=matches, **choice)


def cases(data_dir):
    """Show all changed validation counts and two contrasting OR3 examples when available."""
    probes = load_probes(data_dir / "probes.json")
    validation = load_instances(data_dir / "validation.json")
    hashes = read_json(EVIDENCE / "protocol-200.json")["data_hashes"]
    if digest(probes) != hashes["probes"] or digest(validation) != hashes["validation"]:
        raise ValueError("validation data or probes differ from the protocol")
    study = read_json(EVIDENCE / "search-200.json")
    baseline = evaluate(Program(BF_CODE), validation)["counts"]
    for run in study["runs"]:
        for case, count, bf in zip(validation, run["validation_counts"], baseline, strict=True):
            if count != bf:
                yield witness(study, run, case, probes, count, bf)

    path = data_dir / "heldout/or3.json"
    if not path.exists():
        return
    protocol = read_json(EVIDENCE / "protocol-60.json")
    if sha256(path.read_bytes()).hexdigest() != protocol["heldout_files"]["heldout/or3.json"]:
        raise ValueError("OR3 file checksum mismatch")
    instances = load_instances(path, allow_heldout=True)
    study = read_json(EVIDENCE / "search-60.json")
    final = read_json(EVIDENCE / "final-60.json")
    if final["seal_id"] != study["seal"]:
        raise ValueError("OR3 results belong to another seal")
    methods = final["splits"]["or3"]
    bf = methods["BF"]["counts"]
    ranked = []
    for run in study["runs"]:
        method = methods[f"{run['arm']}_seed{run['seed']}"]
        if method["code_hash"] != run["winner_hash"]:
            raise ValueError("OR3 source checksum mismatch")
        deltas = [x - y for x, y in zip(method["counts"], bf, strict=True)]
        ranked.append((sum(deltas), deltas, run))
    # Illustrate the first gain of the best total and the largest loss of the worst total.
    ranked.sort(key=lambda row: row[0])
    for total, deltas, run in (ranked[0], ranked[-1]):
        if total == 0:
            continue
        i = next(i for i, d in enumerate(deltas) if d < 0) if total < 0 else deltas.index(max(deltas))
        yield witness(study, run, instances[i], probes, bf[i] + deltas[i], bf[i])


def explain(data_dir):
    """Print event-level fractions and one-based item positions for the replayed choices."""
    rows = search_traces(data_dir)
    for row in rows:
        print("{budget} steps {arm}: BF traces {bf_trace}/{measured} ({bf_fraction:.2%})".format(**row))
    for row in cases(data_dir):
        print(("{budget} steps {arm}/{seed} (winner {winner}) {instance}: position {position}, "
               "item={item}, BF {bf_before}->{bf_after}, rule {rule_before}->{rule_after}, "
               "minimum later item {min_future}, bins {bf_bins}->{rule_bins} (delta {delta:+d}), "
               "{probes} probes match BF: {bf_match}").format(**row))
    if not (data_dir / "heldout/or3.json").exists():
        print("OR3 examples omitted. Supply --data data_with_or3 to include them.")
    return rows


def main():
    """Read the public splits by default, with optional independently extracted OR3 data."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "data")
    explain(parser.parse_args().data)


if __name__ == "__main__":
    main()
