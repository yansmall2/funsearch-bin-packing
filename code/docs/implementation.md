# Implementation guide

The search proposes a function called `priority(item, bins)`. The simulator owns the packing state. The function sees the current item and a copy of the feasible residual capacities in opening order. It returns one score per entry. This division lets every arm use the same feasibility checks, tie rule and objective.

## One request from start to finish

1. `experiment._execute_run` passes a configuration, the search instances, the development probes and a provider to `run_search`. The runner measures First Fit (FF) and Best Fit (BF) and seeds every island with both.
2. `Database.parents()` chooses an island and up to two parents. `build_messages` includes their source and measured search results. The runner saves a pending request before calling the provider and appends the response before parsing it.
3. `extract_response` separates formatting issues from source recovery. An exact cache hit can add an existing measurement to the current island. For a new source, `Program` checks the syntax. Arms C and D then apply the behavioral screen.
4. An eligible, unaudited match records a skip. Otherwise the runner measures the rule on the search split. A successful result can enter the cache, the database and the screening index. A failed evaluation has no score. An audit compares the candidate with the representative that triggered that audit.
5. The runner appends the decision to `events.jsonl`, updates progress and clears the pending record. The next prompt depends on the updated population. This is why parallelism runs across arms while each stream remains sequential.
6. After the last request, validation ranks the search shortlist. The seal binds the selected sources to the protocol and study logs. Final evaluation reads the held-out splits only after the separate evaluation claim.

## The 15 pinned Python files

The list comes from `funpack.protocol.CORE_FILES`. Both protocols store the SHA-256 of the raw bytes of each file. The analysis scripts sit outside this list so report formatting and offline inspection can change without changing the search.

### Entry points

| Module | Interface and design |
| --- | --- |
| [formal.py](../formal.py) | `main(argv)` dispatches `draft`, `freeze`, `run`, `seal` and `evaluate`. It compares the runtime API configuration with the snapshot before reading a key and passes the frozen plan to `experiment.main`. Separate flags gate spending and held-out access. |
| [experiment.py](../experiment.py) | `baselines(data_dir, out_dir)` measures the reference scorers. `_execute_run(job, ...)` combines one adaptive search with `select_validation(run_dir, validation, timeout_seconds)`. The latter records all shortlist outcomes in `selection.json`. `main(argv)` schedules arms by seed, handles a shared stop signal, allocates setup time and writes `study.json`. |
| [milestone.py](../milestone.py) | `main(argv)` provides the historical `check`, `run` and `finish` commands. `finish()` checks completion, seals selections and calls the audit summary. Its 50-step preset is separate from the two studies in this report. |

### Data and scoring

| Module | Interface and design |
| --- | --- |
| [funpack/__init__.py](../funpack/__init__.py) | Exposes `__version__`. Importing the package does not start a study, initialize a provider or read data. |
| [funpack/data.py](../funpack/data.py) | `generate_suite(out_dir, notebook_path=None)` writes deterministic wrappers and a manifest. `_extract_or3` verifies the notebook and reads a literal dictionary. `load_instances(path, allow_heldout=False)` checks item and collection hashes. `_generate_probes` collects development states and `load_probes` verifies their count, origin, uniqueness and feasibility. |
| [funpack/packing.py](../funpack/packing.py) | `validate_items` rejects invalid capacities and items. `choose_index(scores, n)` checks shape and finiteness. `pack(items, capacity, scorer, trace=False, state_callback=None)` returns bin count and residuals, optionally bin assignments. The callback sees pre-choice states for probe construction. `evaluate(scorer, instances)` returns ordered counts, their mean and one trace hash per instance. |
| [funpack/programs.py](../funpack/programs.py) | `extract_response(text, prompt_mode)` returns code, strategy and format diagnostics. `Program(code)` accepts a single function with the prescribed signature and translates allowed syntax into bounded operations. `ProgramError` reports invalid source, output or resource use. `FF_CODE` and `BF_CODE` go through the same interpreter as proposals. |

The interpreter limits source to 12 KiB, the syntax tree to 1,024 nodes and depth 40, lists to 4,096 entries and execution to 50,000 steps per call. Numeric intermediates must be finite with magnitude at most 10¹². Only the listed numerical helpers are available. `language_prompt()` describes these restrictions to the model. The interpreter accepts a small scoring language and provides no facility for arbitrary Python execution.

### Search and screening

| Module | Interface and design |
| --- | --- |
| [funpack/database.py](../funpack/database.py) | `Database(seed, islands, temperature, cluster_cap)` groups records by their full count vector. `add` keeps up to 20 distinct short programs per cluster by default. `parents` samples clusters without replacement, favoring lower means, then favors shorter members. `reset` replaces the weaker half of islands with best records from randomly chosen survivors. |
| [funpack/prompts.py](../funpack/prompts.py) | `prompt_version` and `build_messages(mode, parents, enhanced_version=...)` select the template. The parent whitelist contains code, counts and mean bins. This keeps validation scores, audit outcomes and fingerprints out of the prompt. |
| [funpack/screening.py](../funpack/screening.py) | `fingerprint(program, states)` returns chosen feasible-list indices. `BehavioralScreen.probe` returns a representative, prefix and tail when applicable. `register` indexes measured results. `protects_bf`, `is_disabled` and `disable` keep collision handling local to the complete signature. |
| [funpack/search.py](../funpack/search.py) | `run_search(instances, probes, provider, config, out_dir, stop_requested=...)` owns one run's cache, audit random stream, database and logs. Cache keys combine source with a digest of the data, language, evaluator, source snapshot and timeout. The final summary retains the five best measurements across the entire run, even after island resets. |

### Provenance and cost

| Module | Interface and design |
| --- | --- |
| [funpack/providers.py](../funpack/providers.py) | `OfflineProvider.generate(messages)` returns fixtures for integration checks. `preflight` validates configuration locally. `ApiProvider.estimate_reservation` bounds expected spending before `generate` attempts a request. The client rejects redirects, redacts secrets and reports usage or failure. |
| [funpack/ledger.py](../funpack/ledger.py) | `budget_signature` identifies public settings. `BudgetLedger(path, config).reserve(cost)` atomically checks both caps and increments attempts. `settle` records known usage or retains the reservation. `summary` survives restarts. Integer monetary units and SQLite transactions prevent concurrent workers from spending the same balance. `extend_request_limit` records an authorized change to the cap. |
| [funpack/protocol.py](../funpack/protocol.py) | `freeze_protocol` snapshots the plan, public settings, source and data. `load_protocol` rechecks the snapshot and Python version. `validate_runtime` rejects overrides. `seal_candidates` checks completeness, logs and winners. `evaluate_final` verifies the seal and reserves a single evaluation claim before opening the benchmarks. |
| [funpack/storage.py](../funpack/storage.py) | `digest` hashes canonical UTF-8 JSON with sorted keys and compact separators. `read_json`, `write_json` and `append_jsonl` support snapshots and event logs. `source_hashes` and `environment` record code and runtime provenance. Raw file checksums use the file bytes directly. |

## From public records to report rows

In `search-60.json` and `search-200.json`, a run's events are ordered by request. Indices −1 and −2 denote FF and BF. Positive indices are one-based request positions. An event's measurement, when present, points to a source and count vector and stores a digest of all assignment hashes. The shared tables use zero-based indices. `results.verify_run` rebuilds parent messages in order and checks their digests. It takes a snapshot after request 60 before processing later events.

`explain_decisions.py` computes the BF digest with the same simulator. It compares this digest with each successful event, including successful audits. For a witness it packs both rules with tracing enabled, walks their common assignment prefix and reconstructs the residuals immediately before the first disagreement. The printed item position is one-based. The final delta includes every later decision.

`replay_probe_counts.py` expands the indexed sources in `probe-streams.json` and checks the ordered source hashes against the published replay. Each policy starts from FF and BF. The off-screen results are used after the screening decisions to score skipped events. `plot_results.py` reads the archived replay totals and uses verified selection rows, trace counts and paired benchmark differences for its CSV files and figures. [The protocol](experimental_protocol.md) defines the denominators.
