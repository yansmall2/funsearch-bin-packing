# Reproduce the CS5491 Final Project

Run all commands from `code/`. The [protocol](docs/experimental_protocol.md) defines the comparisons and the [implementation guide](docs/implementation.md) maps the 15 pinned files to their interfaces.

The [architecture guide](ARCHITECTURE.md) follows a candidate through generation, screening and evaluation. [Documentation coverage](DOCUMENTATION.md) explains which files the frozen protocols protect and how to verify their hashes.

## Environment and one-command verification

Use **CPython 3.13.5**. The frozen protocol checks the full version string. Search, replay and numerical verification use the standard library. The figures and the complete test suite also use Matplotlib 3.10.0. In a local virtual environment, install the pinned plotting dependency once.

```sh
python --version
python -m pip install -r requirements.txt
python -B reproduce.py
python -B plot_final_report.py
```

The reproduction command needs no key or network connection after setup. It checks both protocols, verifies prompt digests and winner selection, checks the sealed final records and compares archived C/D statuses with the public proposal streams. It then explains decisions, writes the tables and figures and runs the test suite. It stops at the first failed stage. On Windows, verification took 216.4 seconds with public files alone and 227.2 seconds with both final datasets. Processor speed and load affect elapsed time.

If `data_with_or3/` exists, the command checks and repacks both held-out files. An incomplete directory will fail that check. Without this directory, the command verifies the archived final records and reports the optional OR3 examples as omitted. The full three-policy replay has a separate command below. The default figures use the recorded replay results.

The final line reads `Reproduction complete in ... seconds.` Tests that exercise the paid-run guard deliberately print rejection messages. Read the unittest summary and process exit code for the outcome. A public checkout without the optional notebook and OR3 files skips two data-dependent tests.

## Offline numerical checks

| Command | Scope and expected output |
| --- | --- |
| `python -B scripts/run_study.py check` | Check the two frozen settings, source bytes and input checksums. Expect 720 and 2,400 planned requests. No request is sent. |
| `python -B results.py --budget 60` | Rebuild 720 prompts, audit the recorded matches and verify 12 validation selections. All tie BF at 267.7. |
| `python -B results.py --budget 200` | Rebuild 2,400 prompts and 12 selections. Compare each run with its own step-60 prefix. Expect 9 search and 1 validation improvements. |
| `python -B results.py --final60` | Verify the seal, winner digests and count differences. BF totals are 7,991 on Synthetic Test and 4,240 on OR3. |
| `python -B explain_decisions.py` | Compare complete action traces on 30 search instances and replay the two validation gains. |
| `python -B -m unittest discover -s tests -q` | Run the simulator, interpreter, protocol, ledger, search and report tests. Allow about 10–15 seconds. |

Omit `--budget` to verify both studies. The default checks repack baselines, shortlisted candidates and audit pairs. To recompute search counts and trace digests for every successful candidate, use `python -B results.py --all-search`. This is a longer CPU-only check. None of these commands sends proposals to a provider.

The [60-step](evidence/search-60.json) and [200-step](evidence/search-200.json) archives store ordered events, parent indices, message digests, shared program and count tables, trace digests and audits. The archive verifier can rebuild messages from measured parents without private response logs. Changing even the line endings of the frozen sources can invalidate a protocol.

### Reading the trace results

The numerator counts successful candidate evaluations with the same ordered bin assignments as BF on every search instance. The denominator counts all successful candidate evaluations, including audited ones.

| Budget | A | B | C | D |
| --- | ---: | ---: | ---: | ---: |
| 60 | 108/151 | 82/148 | 119/133 | 57/149 |
| 200 | 263/508 | 180/537 | 159/382 | 143/509 |

For both D/101 and D/202 at 200 steps, the first difference on `validation_009` occurs at item 7, size 21. BF uses a space of 36 and leaves 15. The winners use 41 and leave 20. Every later item is at least 20. Both use 257 bins against BF's 258 and match BF on every probe. The final difference includes all subsequent choices.

## Data and optional final-benchmark replication

The public [data directory](data) contains development, search, validation, probes and the manifest. To regenerate synthetic inputs including the synthetic test split in a separate directory, run the following.

```sh
python -B scripts/prepare_data.py --out-dir data_reproduced
```

To independently repack the sealed winners, prepare both held-out files together. Only the fetch command needs network access if the notebook is absent. The script verifies an existing copy before reusing it. The extractor checks the pinned SHA-256 and parses the literal OR3 dictionary without executing notebook cells. See [third-party notices](THIRD_PARTY_NOTICES.md).

```sh
python -B scripts/fetch_or3_source.py
python -B scripts/prepare_data.py --out-dir data_with_or3 --notebook references/funsearch/bin_packing.ipynb
python -B results.py --verify-final60-data data_with_or3
python -B explain_decisions.py --data data_with_or3
```

The verifier checks both benchmark file hashes, runs FF, BF and all 12 sealed 60-step programs and compares every instance count with [final-60.json](evidence/final-60.json). It does no selection. The 200-step extension stops at validation.

The OR3 examples use the first gain of the lowest-total program and the largest loss of the highest-total program. B/101 first departs from BF on `u500_00` at item 22, size 33. It leaves 33 from 66 while BF leaves 32 from 65. It finishes two bins ahead. D/202 first departs on `u500_06` at item 9, size 30. It leaves 44 from 74 while BF leaves 29 from 59. It finishes three bins behind.

## Offline probe-count replay

The default input is [probe-streams.json](evidence/probe-streams.json). It contains the ordered sources for six C/D runs, including proposals skipped in the original search. No local study directory is required. Start with a fresh output filename.

```sh
python -B replay_probe_counts.py --streams evidence/probe-streams.json --workers 6 --out outputs/probe-count-replay.json
```

For a single worker use `--workers 1`. The archived measurements sum to 4,879 CPU seconds across policies and streams. Concurrent workers reduce elapsed time. The script reconstructs the probes, checks each source stream against its archived digest and verifies all 128-probe statuses, tracked counters and best search means. It writes the replay only after all streams pass. CPU times vary between runs.

| Screen | Full attempts | Skips | Better skips | Worse best search result |
| --- | ---: | ---: | ---: | ---: |
| Off | 999 | 0 | 0 | 0/6 |
| 32 | 899 | 113 | 17 | 1/6 |
| 128 | 897 | 116 | 22 | 2/6 |

A better skip uses fewer total search bins than the representative at that step. The unit is a proposal event, so a repeated skip can count again. Skipped sources do not populate the exact cache. Consequently the change in full attempts can differ from the number of skips. Changing the probe set also changes BF protection, audit eligibility and later fingerprint disabling.

The 128-probe policy attempted 897 full evaluations. Six failed, leaving 891 measured traces across C and D. In the request breakdown, these six failures belong to the error category along with proposals that failed before a full evaluation. Each of the 1,200 requests appears exactly once.

For the original local log layout, pass the parent of `C_seed101/`, `D_seed101/` and the other four directories. This alternative checks the logged generator and prompt digests.

```sh
python -B replay_probe_counts.py --study-dir /path/to/run_200 --workers 4 --out outputs/from-logs.json
```

## Final report figures and tables

From `code/`, run `python -B plot_final_report.py` after installing the requirements. This takes about one second on the reference machine. It reads the public JSON archives and replaces derived files in `outputs/report/`. It never calls a model or requires the optional OR3 input. Use `--out DIR` to select another output folder. The plots use Times New Roman when installed and fall back to DejaVu Serif.

| Report item | Output or source | Expected values |
| --- | --- | --- |
| Table 1 | [Frozen comparison](docs/experimental_protocol.md) | Two prompts crossed with screening on or off |
| Table 2 | `table2.csv` | 12 seed rows and four means. Validation at 60 steps is 267.7 for every run. |
| Figure 1 | `search.png` | Running best total bins saved over BF, from 0 to at most 5 across the 30 search instances |
| Figure 2 | `or3.png` | B/101 saves 17 bins and D/202 uses 11 extra bins over the 20 OR3 instances |
| Table 3 | `table3.csv` | 508, 541, 382 and 515 full attempts for A through D |
| Table 4 | `table4.csv` | 999, 899 and 897 attempts, with 0, 17 and 22 better skips |

The script prints CNY 8.07 in estimated token use and CNY 0.28 in separate reservations. CSVs retain unrounded measurements. Timing in the tables comes from the original runs. See [the replay command](#offline-probe-count-replay) to measure a new replay on this computer.

## Supplementary tables and figures

```sh
python -B plot_results.py --out-dir outputs
```

The standalone script reconstructs the long-run selections, which takes most of the plotting time. Both this command and `reproduce.py` accept `--out-dir`. They replace the derived tables and figure pairs in that directory. The replay command preserves existing replay files.

| Output | Contents |
| --- | --- |
| `budget.csv` | One row per long run with its prefix and final winners, means and strict improvement flags |
| `final60.csv` | Split and seed totals, BF totals, program minus BF and the arm mean of those differences |
| `traces.csv` | Requests, text hits, skips, errors, full BF and other traces, denominators and fractions |
| `screening.csv` | Three policy summaries from [the fixed-stream replay](evidence/probe-count-replay.json) |
| `fig1_budget_and_test.{png,pdf}` | Within-run improvements and paired final bin differences. Symbols identify seeds and bars show group means. Negative values favor the selected program. |
| `fig2_screening_and_equivalence.{png,pdf}` | Five exclusive outcomes per request and the evaluation cost versus better skips. The CSV retains counts too small to label inside a bar. |

PNG files use 300 DPI. PDFs use vector geometry and embedded TrueType text. Matplotlib prefers Times New Roman and falls back to Liberation Serif or DejaVu Serif. The noninteractive backend works without a display.

## Optional new paid replicate

These commands start a **new paid study**. They are outside offline reproduction. Check the endpoint, budget and available credit first. The launcher reads `DEEPSEEK_API_KEY` or asks for it in an interactive terminal. It translates the historical variable name in the child process only. Keep credentials out of JSON and source control.

```sh
python -B scripts/run_study.py check
python -B scripts/run_study.py run --budget 200 --out-dir run_new_200 --allow-paid
python -B formal.py seal --protocol evidence/protocol-200.json --study run_new_200/study --data data --output run_new_200/study/candidates-sealed.json
python -B audit_and_cost.py --study run_new_200/study --data data --out-dir run_new_200/audit
```

For the main design, replace 200 with 60 throughout those commands. The presets schedule 2,400 and 720 requests respectively and require four parallel arms. The frozen ceiling is CNY 100. Request caps of 3,132 and 724 reflect the original cumulative attempts. A new replicate uses its own output directory and ledger. The original studies took 1,868.2 and 495.4 seconds respectively. Endpoint behavior and responses may change. Preserve incomplete logs if the provider stops a run.

## Earlier model trial

An earlier model trial used the same benchmarks. Its results are separate from the two studies above. `python -B results.py --history` checks two pilot examples and summarizes the [earlier fixed-stream replay](evidence/replay.json). Running `replay_archive.py` itself requires a checkout of the revision identified by [historical-summary.json](evidence/historical-summary.json).
