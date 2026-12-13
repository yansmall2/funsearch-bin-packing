# Prompt Design and Behavioral Screening for FunSearch in Online Bin Packing

**CS5491 Final Project · Group G004**

An item arrives before the next one is known. Which open bin should receive it? We use FunSearch to propose scoring rules and compare them with Best Fit (BF). We study whether a prompt about bin choices changes the rules' behavior, how often more search helps on validation, and what short behavioral screens miss.

[Final report (PDF, 5 pages + references)](report/final.pdf) · [Milestone report](report/milestone.pdf) · [Reproduction guide](code/README.md) · [Experimental protocol](code/docs/experimental_protocol.md) · [Implementation](code/docs/implementation.md)

## Main findings

Each study crossed two prompts with screening on or off, using three seeds per arm. A and C used the basic prompt. B and D used the mechanism prompt. C and D screened proposals after checking for identical source text.

- **Validation and test.** All 12 independently selected 60-step rules tied BF at 267.7 mean validation bins. On the sealed benchmarks, B/101 used 8 fewer bins than BF on Synthetic Test and 17 fewer on OR3. B/202 tied BF on both. The variation across seeds matters with only three runs per arm.
- **Search budget.** From step 60 to step 200 within the same long runs, the best search mean improved in 9 of 12 runs. The selected validation mean improved in 1 of 12. Two D winners saved one validation bin on the same sequence. One of those winners was already available at step 26.
- **Behavior.** Both D winners agreed with BF on all 128 probes. At item 7 of `validation_009`, BF left 15 units, below the smallest later item. The two rules left 20. A probe match can conceal a meaningful decision change.
- **Screening.** On 1,200 fixed C/D proposals, 128 probes reduced full evaluation attempts from 999 to 897. Of the 116 skipped proposals, 22 beat their representatives. Two of the six runs ended with a worse best search score than with screening off.

Only the 60-step study reports held-out results. The exploratory 200-step extension ends at validation. The [evidence](code/evidence) includes the frozen protocols, measured programs, prompt digests and proposal streams.

## Reproduce the results

Use **CPython 3.13.5**. The protocol checks the exact version. In an activated virtual environment, run these commands from the repository root.

```sh
cd code
python -m pip install -r requirements.txt
python -B scripts/run_study.py check
python -B reproduce.py
python -B plot_final_report.py
```

The last command rebuilds the figures and numerical tables used in [the final report](report/final.pdf). It takes about one second on the reference machine. Look in `code/outputs/report/` for `search.png`, `or3.png` and `table2.csv` through `table4.csv`. Table 1 describes the four conditions in [the experimental protocol](code/docs/experimental_protocol.md). The other figures produced by `reproduce.py` are supplementary checks.

After dependency setup, the commands work offline without an API key. Allow about four minutes on the reference machine. Expect 720 and 2,400 matching prompt hashes, 12 verified selections per budget, the 9/12 and 1/12 comparison, BF trace fractions, four CSV files, two PNG/PDF figure pairs and a passing test suite. The last line reports elapsed time. Without the optional benchmark inputs, the verifier checks archived final counts and skips the corresponding data-dependent tests.

To rerun all three screening policies on the original streams, use the separate, longer command from `code/`. It requires a new output filename.

```sh
python -B replay_probe_counts.py --workers 6 --out outputs/probe-count-replay.json
```

| Policy | Full attempts | Skips | Skips beating the representative | Runs worse than Off |
| --- | ---: | ---: | ---: | ---: |
| Off | 999 | 0 | 0 | 0/6 |
| 32 probes | 899 | 113 | 17 | 1/6 |
| 128 probes | 897 | 116 | 22 | 2/6 |

The six-worker replay took about 17½ minutes of elapsed time on the reference machine. The archived measurements sum to about 81 CPU minutes across all streams. See the [command guide](code/README.md) for independent OR3 extraction, figure generation and optional paid replication.

## Repository map

| Path | Contents |
| --- | --- |
| [code/funpack](code/funpack) and [code](code) | Simulator, bounded scoring language, search loop, protocol and launchers |
| [code/configs](code/configs) | Plans and public provider settings |
| [code/data](code/data) and [code/evidence](code/evidence) | Checksummed development, search, validation and probe inputs, plus archived outcomes |
| [code/scripts](code/scripts) and [code/tests](code/tests) | Data preparation, study checks and regression tests |
| [code/docs](code/docs) | Module interfaces, data flow, selection rules and cost accounting |
| `code/outputs/` | Locally generated tables, figures and replay files, ignored by Git |
| [report](report) | Final report PDF (`report/final.pdf`) and earlier milestone report (`report/milestone.pdf`) |

[Research references and data attribution](code/THIRD_PARTY_NOTICES.md)
