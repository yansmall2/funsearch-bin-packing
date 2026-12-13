"""Build the report tables and paired figures from the public experiment records."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path
from statistics import mean

import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator

from explain_decisions import search_traces
from funpack.storage import read_json
from replay_probe_counts import summarize
from results import EVIDENCE, ROOT, verify_run

BLUE, RUST, INK = "#23669A", "#B8531D", "#192F43"
STYLE = {
    "font.family": "serif", "font.serif": ["Times New Roman", "Liberation Serif", "DejaVu Serif"],
    "font.size": 11, "axes.labelsize": 11, "axes.titlesize": 13, "legend.fontsize": 10,
    "pdf.fonttype": 42, "axes.spines.top": False, "axes.spines.right": False,
    "axes.edgecolor": "#8795A1", "axes.axisbelow": True, "text.color": INK,
    "axes.labelcolor": INK, "xtick.color": INK, "ytick.color": INK, "legend.frameon": False,
}


def budget_rows(verified):
    """Compare each long run with its own shortlist after its first 60 requests."""
    rows = []
    for run in verified:
        search, validation, winner = run["prefix"]
        rows.append(dict(arm=run["arm"], seed=run["seed"], winner_60=winner,
                         winner_200=run["winner"]["index"], search_60=search, search_200=run["search"],
                         validation_60=validation, validation_200=run["validation"],
                         search_improved=run["search"] < search,
                         validation_improved=run["validation"] < validation))
    return rows


def final_rows(final):
    """Subtract BF totals within each split and average paired differences across seeds."""
    rows = []
    for split, methods in final["splits"].items():
        bf = methods["BF"]["counts"]
        for name, checksum in sorted(final["winners"].items()):
            arm, seed = name.split("_seed")
            record = methods[name]
            if record["code_hash"] != checksum or len(record["counts"]) != len(bf):
                raise ValueError("unpaired final result")
            total = sum(record["counts"])
            rows.append(dict(split=split, arm=arm, seed=int(seed), bins=total,
                             bf_bins=sum(bf), delta=total - sum(bf)))
    for row in rows:
        row["group_mean_delta"] = mean(r["delta"] for r in rows
                                       if (r["split"], r["arm"]) == (row["split"], row["arm"]))
    return rows


def tables(verified=None, traces=None):
    """Accept already verified results from reproduce.py to avoid repeating the simulation."""
    if verified is None:
        study = read_json(EVIDENCE / "search-200.json")
        verified = [verify_run(study, run) for run in study["runs"]]
    return {
        "budget": budget_rows(verified),
        "final60": final_rows(read_json(EVIDENCE / "final-60.json")),
        "traces": traces if traces is not None else search_traces(ROOT / "data"),
        "screening": summarize(read_json(EVIDENCE / "probe-count-replay.json")["runs"]),
    }


def panels(titles, widths):
    """Use aligned panels and reserve space below the axes for shared keys."""
    fig, axes = plt.subplots(1, 2, figsize=(10.6, 4.1), width_ratios=widths)
    fig.subplots_adjust(left=.07, right=.98, top=.86, bottom=.26, wspace=.31)
    for ax, title in zip(axes, titles):
        ax.set_title(title, loc="left", weight="bold", pad=13)
        ax.tick_params(length=3)
    return fig, axes


def budget_figure(budget, final):
    """Display strict improvements and all seed-level final differences, including ties."""
    fig, (left, right) = panels(("(a)  Within-run gains, step 60 to 200",
                                "(b)  Sealed 60-step programs"), (1, 1.45))
    gains = [sum(r[key] for r in budget) for key in ("search_improved", "validation_improved")]
    bars = left.bar(["Search", "Validation"], gains, width=.56, color=[BLUE, RUST])
    left.bar_label(bars, labels=[f"{n} / {len(budget)}" for n in gains], padding=4, weight="bold")
    left.set_ylim(0, len(budget) * 1.08)
    left.yaxis.set_major_locator(MaxNLocator(nbins=6, integer=True))
    left.set_ylabel("Runs with a lower mean bin count")
    left.grid(axis="y", color="#DFE6EB")
    left.text(.5, -.26, "Each run is compared with its own prefix.", ha="center",
              transform=left.transAxes, fontsize=10)

    arms = sorted({r["arm"] for r in final})
    seeds = sorted({r["seed"] for r in final})
    markers = dict(zip(seeds, ("o", "^", "s"), strict=True))
    right.axhline(0, color="#798996", linewidth=1)
    right.grid(axis="y", color="#DFE6EB")
    # Offset the three seeds within each split so equal bin totals remain visible.
    for i, arm in enumerate(arms):
        for split, offset, color in (("test", -.2, BLUE), ("or3", .2, RUST)):
            group = [r for r in final if r["arm"] == arm and r["split"] == split]
            center = i + offset
            for j, row in enumerate(group):
                right.scatter(center + (j - 1) * .115, row["delta"], marker=markers[row["seed"]],
                              s=38, color=color, edgecolor="white", linewidth=.5, zorder=4)
            right.hlines(group[0]["group_mean_delta"], center - .175, center + .175,
                         color=INK, linewidth=2, zorder=3)
    right.set_xticks(range(len(arms)), arms)
    right.set_ylabel("Δ total bins (program − BF)")
    right.margins(x=.06, y=.12)
    keys = [Line2D([], [], color=c, lw=5, label=name)
            for c, name in ((BLUE, "Synthetic Test"), (RUST, "OR3"))]
    keys.extend(Line2D([], [], marker=m, color=INK, ls="", label=str(s)) for s, m in markers.items())
    keys.append(Line2D([], [], color=INK, lw=2, label="Mean"))
    right.legend(handles=keys, loc="upper center", bbox_to_anchor=(.5, -.16),
                 ncol=len(keys), handlelength=1.1, handletextpad=.35, columnspacing=.85)
    return fig


def screening_figure(traces, screening):
    """Separate request outcomes from the counterfactual comparison on fixed proposals."""
    groups = [r for r in traces if r["budget"] == 200]
    fig, (left, right) = panels(("(a)  Request outcomes at 200 steps",
                                f"(b)  Fixed C/D streams ({screening[0]['requests']:,} proposals)"),
                               (1.21, 1))
    segments = [("text_cache_hit", "Text cache", "#A7C9DD"),
                ("behavior_skip", "Behavior skip", "#E6AA50"),
                ("candidate_error", "Invalid / error", "#8F667C"),
                ("bf_trace", "BF trace", BLUE), ("other_trace", "Other trace", "#187C76")]
    starts = [0] * len(groups)
    for key, name, color in segments:
        values = [r[key] for r in groups]
        bars = left.barh([r["arm"] for r in groups], values, left=starts, height=.62,
                         label=name, color=color)
        # Leave narrow segments unlabelled. Every count is included in the CSV.
        labels = [str(n) if n >= .05 * r["requests"] else "" for n, r in zip(values, groups)]
        left.bar_label(bars, labels=labels, label_type="center", fontsize=10,
                       color=INK if key in ("text_cache_hit", "behavior_skip") else "white")
        starts = [x + n for x, n in zip(starts, values)]
    left.invert_yaxis()
    left.set_xlim(0, max(starts))
    left.set_xlabel("Requests across seeds")
    left.legend(ncol=3, loc="upper center", bbox_to_anchor=(.5, -.22),
                handlelength=1.15, columnspacing=1.1)
    for row, color, marker in zip(screening, (INK, RUST, BLUE), ("s", "^", "o"), strict=True):
        x, y = row["full_attempts"], row["better_skips"]
        right.scatter(x, y, color=color, marker=marker, s=65, zorder=3)
        off = row["screen"] == "off"
        label = "Off" if off else row["screen"] + " probes"
        right.annotate(f"{label}  ({x}, {y})", (x, y), color=color, weight="bold",
                       xytext=(-10 if off else 10, 0), textcoords="offset points",
                       va="center", ha="right" if off else "left")
    right.margins(x=.12, y=.14)
    right.yaxis.set_major_locator(MaxNLocator(nbins=6, integer=True))
    right.grid(color="#DFE6EB")
    right.set_xlabel("Full evaluation attempts")
    right.set_ylabel("Skips that beat their representative")
    return fig


def export(out_dir, data):
    """Write machine-readable rows and render each figure in print and preview formats."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, rows in data.items():
        with (out_dir / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    with plt.rc_context(STYLE):
        for name, draw, a, b in (
            ("fig1_budget_and_test", budget_figure, "budget", "final60"),
            ("fig2_screening_and_equivalence", screening_figure, "traces", "screening"),
        ):
            fig = draw(data[a], data[b])
            try:
                for ext in ("png", "pdf"):
                    fig.savefig(out_dir / f"{name}.{ext}", dpi=300, bbox_inches="tight", pad_inches=.09)
            finally:
                plt.close(fig)
    print(f"Wrote four CSV tables and two PNG/PDF figure pairs to {out_dir}")


def main():
    """Create both figures from a checkout without local study logs or held-out data."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "outputs")
    export(parser.parse_args().out_dir, tables())


if __name__ == "__main__":
    main()
