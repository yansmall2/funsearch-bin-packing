# Architecture of the search code

This document explains what every module in `code/` does, which functions carry the
logic, and how a single model request travels through the system. It exists because the
fifteen core files are hash-pinned by the frozen protocols and therefore cannot carry
added docstrings; see [DOCUMENTATION.md](DOCUMENTATION.md) for that constraint. Nothing
here is required to reproduce the published numbers — `results.py` does that offline —
but it is the map a reader needs before opening `funpack/`.

Line counts are from the revision that produced the published evidence.

## 1. One search step, end to end

A *step* is one request to the model for one candidate rule.

1. `database.Database.parents()` picks an island and two parent programs.
2. `prompts.build_messages()` renders them into a system and user message. Only search-set
   scores may enter a prompt.
3. `providers.ApiProvider.generate()` reserves budget in the SQLite ledger, sends one
   HTTP request, and settles the reservation.
4. `programs.extract_response()` pulls the fenced source out of the reply and reports
   formatting problems separately from validity.
5. `programs.Program` parses that source into a bounded interpreter — never `exec` or
   `eval` — and rejects anything outside the accepted language.
6. An exact repeat of already-measured source is served from a text cache.
7. Otherwise, in screened arms, `screening.BehavioralScreen.probe()` computes a
   128-integer behavioural fingerprint in two stages (32 then 96).
8. A complete fingerprint match is skipped, unless Best Fit protection or a random audit
   forces a full evaluation. Everything else goes to `packing.evaluate()` over the 30
   search sequences, under a wall-clock deadline.
9. A measured record enters the island, an audit compares it against its representative,
   and `screening.BehavioralScreen.register()` stores the fingerprint.
10. Every 50 requests `database.Database.reset()` rebuilds the worst half of the islands.
11. The step is appended to `events.jsonl`; the run's aggregate state goes to
    `progress.json`.

At the end of a run, `experiment.select_validation()` takes the five best search records
and chooses one on the validation split. `protocol.seal_candidates()` later re-derives
that choice from the logs.

## 2. Module map

| File | Lines | Responsibility | Key symbols |
| --- | ---: | --- | --- |
| `funpack/__init__.py` | 3 | Package marker; no logic | — |
| `funpack/programs.py` | 478 | Bounded interpreter for candidate heuristics; response extraction; the language description sent to the model | `Program`, `extract_response`, `language_prompt`, `BF_CODE`, `FF_CODE`, `ProgramError` |
| `funpack/packing.py` | 120 | Deterministic online bin packing and the scorer contract; FF/BF/WF baselines | `pack`, `evaluate`, `choose_index`, `validate_items`, `first_fit_scores`, `best_fit_scores`, `worst_fit_scores` |
| `funpack/screening.py` | 74 | Behavioural fingerprints, two-stage lookup, Best Fit protection, disable-on-mismatch | `BehavioralScreen`, `fingerprint`, `BF_PROTECTED`, `COLLISION_POLICIES` |
| `funpack/database.py` | 64 | Islands, score-vector clusters, parent sampling, periodic resets | `Database.add`, `Database.parents`, `Database.reset` |
| `funpack/prompts.py` | 90 | The basic and mechanism prompt variants | `build_messages`, `prompt_version`, `ENHANCED_VERSIONS` |
| `funpack/providers.py` | 371 | Offline fixtures and the guarded one-attempt API client; configuration preflight | `ApiProvider`, `OfflineProvider`, `preflight`, `BudgetExceeded`, `_NoRedirect` |
| `funpack/ledger.py` | 277 | Persistent, atomic budget accounting in SQLite | `BudgetLedger`, `reserve`, `settle`, `extend_request_limit`, `budget_signature` |
| `funpack/search.py` | 274 | One logged search run: the loop, the metrics, the evidence files | `run_search`, `ARMS`, `EVALUATOR_VERSION` |
| `funpack/protocol.py` | 458 | Draft, freeze, load and validate a protocol; seal winners; run the one final evaluation | `freeze_protocol`, `load_protocol`, `validate_runtime`, `seal_candidates`, `evaluate_final`, `core_source_hashes`, `CORE_FILES` |
| `funpack/data.py` | 273 | Data generation, split checksums, development-only probes, OR3 extraction | `generate_suite`, `load_instances`, `load_probes`, `_generate_probes`, `_extract_or3` |
| `funpack/storage.py` | 43 | Canonical hashing and append-only records | `digest`, `write_json`, `read_json`, `append_jsonl`, `source_hashes`, `environment` |
| `experiment.py` | 267 | Baselines, validation selection, and the four-arm study driver | `baselines`, `select_validation`, `_execute_run`, `main` |
| `formal.py` | 112 | The `draft` / `freeze` / `run` / `seal` / `evaluate` command surface | `main` |
| `milestone.py` | 64 | Check, run and finish the original frozen milestone study | `finish`, `main` |

## 3. The candidate language (`funpack/programs.py`)

Model output is never executed as Python. `Program.__init__` parses the source with
`ast.parse`, then translates every executable node into one of a fixed set of explicit
operations (`_expression`, `_statement`, `_block`, `_arithmetic`, `_helper`, and the
value coercions `_number`, `_collection`, `_truth`, `_name`, `_target`). The module
docstring is explicit that this is a *language boundary*, not an operating-system
sandbox.

The contract is narrow:

- The source must contain exactly one `def priority(item, bins)` — no decorators, no
  annotations, no defaults, no `*args`/`**kwargs`, no other top-level statement.
- `priority` receives the current item and the list of feasible residual capacities, and
  returns one score per bin, in input order.
- Permitted calls are `abs`, `min`, `max`, `sum`, `len`, `round`, `sqrt`, `log`, `exp`,
  all without keyword arguments. No imports, attributes, strings, general loops,
  recursion, generators, list multiplication or external state.

Hard limits, all enforced before or during evaluation:

| Limit | Value |
| --- | --- |
| Source size | 12 KiB |
| AST nodes / depth | 1024 / 40 |
| Evaluation steps | 50,000 |
| Collection length | 4096 |
| Absolute numeric value | 1e12 |
| Absolute input value | 1e9 |
| Response characters | 65,536 |

`language_prompt()` renders the same rules into the system message, so the model is told
the boundary it will be held to. `CODE_LANGUAGE_VERSION` (`funpack-dsl-1`) is hashed into
each run's search context, which means a language change invalidates the text cache.

`extract_response(text, prompt_mode)` separates *formatting* from *validity*: it records
`format_ok` and `format_errors` but still returns recoverable source, so a candidate that
breaks the "one python-labelled block" rule can still be evaluated. In enhanced mode it
also requires a `Strategy:` prefix of at most 80 words and rejects trailing text.

`FF_CODE` and `BF_CODE` are the two seed programs, written in the same language as any
candidate.

## 4. The evaluator contract (`funpack/packing.py`)

The scorer contract is deliberately small and stated at the top of the module:

- Scores are **maximised**.
- Only already-open **feasible** bins reach the scorer, in opening order. Future items are
  never passed to it.
- Ties select the **earliest** bin (`choose_index` returns the first maximum).
- A new bin opens **only** when no open bin fits.

`choose_index` rejects wrong shapes, non-numeric values, booleans, NaN and infinity
before any bin is touched. `validate_items` validates the whole instance up front, so a
malformed sequence fails before scoring rather than half way through.

`first_fit_scores` returns all zeros — equal scores plus the earliest-tie rule *is* First
Fit. `best_fit_scores` returns `-(remaining - item)`, i.e. it maximises the negative
post-placement residual. `worst_fit_scores` exists only to diversify the development
probe pool.

`evaluate(scorer, instances)` returns `counts` (integer bins per sequence), `mean_bins`,
and `trace_hashes` — a SHA-256 per sequence over the full assignment list. The trace
hashes are what make an audit meaningful: two rules can reach the same bin count by
different routes, and the audit treats a trace difference as a real behavioural
difference.

## 5. Behavioural screening (`funpack/screening.py`)

The screen answers one cheap question: does this candidate choose the same bins as a
program that has already been scored?

`fingerprint(program, states)` records the chosen bin index on each probe state, giving
128 integers. `BehavioralScreen` requires exactly 128 states split 32 + 96.

`probe(program)` is two-stage. It computes the 32-state prefix and looks it up; only on a
prefix hit does it compute the 96-state tail. It returns a representative **only** for a
complete 32 + 96 match that is neither disabled nor Best Fit protected. A prefix hit with
a different tail returns `(None, prefix, tail)`, which is not a match.

Three collision policies exist:

| Policy | Behaviour on a complete match |
| --- | --- |
| `retain_representative` | Trust the fingerprint; never disable |
| `disable_on_mismatch_v1` | Trust it, but disable the fingerprint after a failed audit |
| `protect_bf_disable_on_mismatch_v2` | The published policy: Best Fit matches always get a full evaluation, and any other fingerprint is disabled after a failed audit |

Best Fit protection works by recording `bf_fingerprint` from the `seed_bf` record at
registration time. `protects_bf()` then forces every later candidate with that exact
fingerprint to a full evaluation, which is the case where a skip would be most expensive.
The prefix entry is deliberately kept so those candidates still reach the 96-state tail.

`register()` is only ever called with a fully evaluated record — the module comment says
so explicitly — and it refuses to register disabled or BF-protected fingerprints.

`disable()` requires the complete 32 + 96 fingerprint and keeps it disabled for the rest
of the run, including across island resets.

## 6. Population (`funpack/database.py`)

`Database` holds four islands. Within an island, records are grouped by
`tuple(record["counts"])` — the full vector of per-sequence bin counts. Behaviourally
identical programs therefore form one cluster, and each cluster is capped at 20 members,
sorted by code length so short alternative implementations survive.

`parents()` picks an island uniformly at random, then draws up to two clusters with
probability proportional to `exp(-(mean - best) / T)` at `T = 1.0`. Inside the chosen
cluster it prefers shorter code. The weaker parent is returned first, and both parents
carry their measured search scores into the prompt.

`reset()` ranks islands by their best cluster mean, keeps the better half, and rebuilds
the rest from the best program of a randomly chosen survivor.

This is an independent small implementation inspired by FunSearch, not a reproduction of
the distributed system — the module docstring says so.

## 7. Prompts (`funpack/prompts.py`)

`build_messages(mode, parents, enhanced_version)` builds a system message describing the
task and the permitted language, plus a user message containing the parents.

The parent schema is intentionally narrow. Only `code`, `counts` and `mean_bins` are
serialised; any other key a caller might attach — test results, probe signatures, audit
outcomes — is dropped. That is the mechanism that keeps held-out and screening
information out of every prompt.

`prompt_version()` resolves the two published variants:

- `basic_v1` ends with "Return only the Python function in one code block."
- `mechanism_v3` asks for a `Strategy:` statement of at most 80 words before the code,
  names three mechanisms to explore, and explicitly rules out the two transformations
  that provably cannot change behaviour: a score strictly decreasing in residual
  capacity (which preserves Best Fit's ranking) and adding the same item-dependent
  constant to every score. It asks the model to treat its own quality claims as
  hypotheses, and never requests private step-by-step reasoning.

`enhanced_v1` is retained only for historical callers; the frozen plans pin
`mechanism_v3`.

## 8. Model access and budget (`funpack/providers.py`, `funpack/ledger.py`)

`OfflineProvider` replays a fixed list of handwritten fixtures. The module docstring is
blunt about this: offline outputs are plumbing fixtures, never evidence of LLM
effectiveness, and `search.py` records that scope in the run manifest.

`ApiProvider` is a one-attempt synchronous client. A failed or unknown-billing request
keeps its reservation. `_NoRedirect` refuses to follow a redirect, so an `Authorization`
header can never be forwarded to another endpoint.

`preflight(config, allow_paid)` validates everything before a URL is touched: `enabled`
must be true, `allow_paid` must be set, `base_url` must be HTTPS without credentials,
query or fragment, the key must exist only in the named environment variable, the budget
block must carry a currency, a ceiling, both prices and a pricing source, and `extra_body`
must not override request or budget-control fields or contain credentials. The returned
warnings state that reservations are estimates, not a provider billing guarantee.

`BudgetLedger` is one SQLite database treated as one cumulative budget across providers
and restarts. Amounts are stored as integer units of 1e-12 currency to avoid float races.
`reserve()` runs inside a `BEGIN IMMEDIATE` transaction and refuses before network access
if the request cap or the cost ceiling would be exceeded. `settle()` records known token
costs, or marks the row `unknown` and keeps the full reservation. A crash leaves the
reservation in place — unresolved reservations are never auto-refunded, and reopening the
ledger never resets requests or money. `budget_signature()` blocks silently reusing a
ledger under different prices or limits.

## 9. The run loop (`funpack/search.py`)

`ARMS` is the whole experimental design:

| Arm | Prompt | Screen |
| --- | --- | --- |
| A | basic | off |
| B | mechanism | off |
| C | basic | on |
| D | mechanism | on |

`run_search()` refuses to write into a non-empty directory. It then writes
`run_manifest.json` with the config, the resolved method versions, the environment, the
search/probe hashes, the module source hashes, and an `evidence_scope` that is
`formal_comparison` only when a `protocol_id` is present.

The database is seeded with `FF_CODE` and `BF_CODE`, both fully evaluated.

Per request, the order of operations matters for durability:

1. `pending_request.json` is written **before** the call, so an interrupted run does not
   silently lose an attempted request.
2. The paid response is appended to `provider_responses.jsonl` **before** any parsing or
   evaluation, so a parse failure cannot destroy a paid result.
3. Only then is the candidate extracted, cached, screened and evaluated.

`full_record()` wraps the program in a wall-clock deadline (`evaluation_timeout_seconds`,
30 by default) and accumulates `evaluation_seconds` even on failure.

A candidate that matches a representative and is not audited is marked `behavior_skip`:
it is **never** given an invented score and **never** inserted into the database as a
measured program. A probe that raises is counted as `probe_errors` and the candidate is
evaluated in full rather than silently filtered out.

An audit compares both `counts` and `trace_hashes` against the representative. Either
mismatch disables the fingerprint for the rest of the run.

Termination reasons: `request_budget_completed`, `sibling_run_stopped`,
`cost_budget_guard`, `provider_auth_or_balance_error`, `provider_network_error`,
`provider_request_error`, `provider_error`. A provider failure stops this run *and* the
sibling runs, instead of spending the remaining budget on a broken API.

The metrics dictionary is grouped by concern: request accounting, candidate validity,
screening outcomes, audits, Best Fit protection, evaluation counts, and per-phase
timing (`generation_seconds`, `screening_seconds`, `evaluation_seconds`) plus token and
cost totals.

Files written per run: `run_manifest.json`, `pending_request.json`,
`provider_responses.jsonl`, `events.jsonl`, `evaluated.jsonl`, `progress.json`,
`final_info.json`, and — from `experiment.select_validation()` — `selection.json`.

## 10. Protocol lifecycle (`funpack/protocol.py`, `formal.py`)

The lifecycle is `draft` → `freeze` → `run` → `seal` → `evaluate`. Only `run` can spend
money; only `evaluate` can read held-out data.

`freeze_protocol()` writes a signed record containing the resolved plan, the public API
configuration, the total planned request count, the SHA-256 of all fifteen `CORE_FILES`,
a data snapshot (file hashes, semantic hashes, instance counts, held-out file hashes), the
Python version, and `heldout_evaluated: false`. It never enables a provider and never
reads a test file. The record's own note is worth quoting: file hashes are integrity
checks, not proof against deliberate editing, and a model alias does not verify an
immutable backend version.

`load_protocol()` re-checks all of it on every call: the signature, the plan schema, the
core source hashes, the Python version, and the data snapshot. `validate_runtime()`
additionally rejects any runtime argument that differs from the frozen plan, and requires
`provider=api`, `stage=all` and an enabled configuration.

`seal_candidates()` is the strongest check in the codebase. `_inspect_study()` requires
that exactly the planned arms and seeds finished once each, that no run has a pending
request, that the request indices in `events.jsonl` and `provider_responses.jsonl` are
contiguous and complete, that every prompt checksum matches the recorded messages, that
every response is a real paid API response for the frozen model, that every measured
record's counts are consistent with its mean, that the top-five shortlist can be
recomputed from the measured records, and that the selected winner follows
`search top5; validation mean; search mean; code length; hash`. Only then are the winners
signed into a seal file.

`evaluate_final()` requires `--allow-heldout`, verifies the seal still matches the study,
checks the held-out file checksums, reserves a one-shot `final_evaluation_claim.json`
**before** reading any benchmark, and then scores FF, BF and every sealed winner once.
`_evaluate_frozen()` keeps every instance result, including failures: a single failed
instance makes that method's split mean undefined rather than being averaged away.

## 11. Data (`funpack/data.py`, `funpack/storage.py`)

| Split | Instances | Role |
| --- | ---: | --- |
| development | 10 | sole source of probe states |
| search | 30 | the objective the loop optimises |
| validation | 10 | selects the winner within a run |
| test (held out) | 30 | one final evaluation |
| OR3 (held out) | 20 | one final evaluation |

Each synthetic sequence is 500 item sizes drawn uniformly from 20 to 80 with capacity
100. Splits are checked for overlap by hashing capacity plus ordered items, excluding id
and seed, and `generate_suite()` refuses to overwrite a file whose bytes changed.

`load_instances(path, allow_heldout=False)` raises `PermissionError` for the test and OR3
splits unless the caller opts in explicitly. This is a workflow safeguard, not encryption.

`_generate_probes()` replays First Fit and Best Fit over the development split,
collecting states where at least two bins are feasible, and adds Worst Fit trajectories
only if 128 unique states are not yet available. It then samples 128 states with a fixed
seed. `load_probes()` re-checks the count, the checksum, the value ranges, that every
state has at least two feasible bins, that no state is duplicated, and that every state's
source split is `development`.

`_extract_or3()` reads the OR3 assignment out of the upstream FunSearch notebook through
`ast`, and never executes the notebook.

`storage.digest()` is a canonical-JSON SHA-256 used for every content hash in the project.
`write_json` writes through a temporary file; `append_jsonl` flushes each line;
`source_hashes()` hashes every `.py` under a root.

## 12. Entry points

`experiment.py` is the study driver. It defaults to offline, refuses a non-empty output
directory, and preflights before creating any output. One `ApiProvider` spans every arm
and seed, so the cap is study-wide rather than accidentally per run. With
`--parallel-arms` it runs one process per arm and propagates a `STOP` file so a failed run
stops its siblings. When a protocol is present it rebuilds the development probes and
times the reconstruction, charging that cost to the screened arms only — and it fails if
the rebuilt probes differ from the frozen ones.

`formal.py` is the command surface: `draft` writes an unresolved non-executable plan,
`freeze` pins it, `run` requires `--allow-paid`, `seal` locks the winners, `evaluate`
requires `--allow-heldout`. It prompts for the key only after the immutable setup and the
destination have passed, and clears the key from the environment afterwards.

`milestone.py` is the original frozen milestone path (`check` / `run` / `finish`) against
`evidence/protocol.json`, and requires 600 request slots with thinking explicitly
disabled.

## 13. Evidence in this repository

| File | Contents |
| --- | --- |
| `evidence/protocol-60.json` | Frozen 60-step protocol: 4 arms x 3 seeds x 60 calls = 720 requests |
| `evidence/protocol-200.json` | Frozen 200-step protocol: the same design at 200 calls = 2,400 requests |
| `evidence/credential-recovery.json` | Why the original protocol was replaced: four excluded attempts, one HTTP 401 per arm, no model output |
| `evidence/extension-200.json` | The authorised budget extension from the 60-step to the 200-step study |
| `evidence/search-60.json`, `search-200.json` | Per-run search and validation results |
| `evidence/final-60.json` | Final held-out counts for the sealed 60-step winners |
| `evidence/replay.json`, `probe-count-replay.json` | Fixed-proposal replays used for the screening cost analysis |
| `evidence/historical-summary.json` | Earlier pilot examples |

The held-out data files themselves are not published; only their SHA-256 values and the
final results derived from them are.

## 14. Guards and what they refuse

| Guard | Where | Failure |
| --- | --- | --- |
| Core source hashes | `protocol.load_protocol` | `core source changed after freezing; do not relabel existing results` |
| Python version | `protocol.load_protocol` | `Python version changed after freezing` |
| Data snapshot | `protocol.load_protocol` | `data changed after freezing: ...` |
| Runtime overrides | `protocol.validate_runtime` | `runtime setting differs from protocol: ...` |
| Held-out splits | `data.load_instances` | `held-out split is sealed; final evaluation requires allow_heldout=True` |
| Paid calls | `providers.preflight` | `paid calls require the explicit allow_paid flag` |
| Budget | `ledger.BudgetLedger.reserve` | `persistent remaining budget cannot cover reservation; no request attempted` |
| Ledger reuse | `ledger.BudgetLedger.__init__` | `ledger configuration/price/budget signature differs; do not reset or replace it to bypass a cap` |
| Evidence overwrite | `search.run_search`, `experiment.main` | `Refusing to overwrite run directory` / `use a NEW output directory` |
| Sealed data | `data.generate_suite` | `refusing to overwrite changed/frozen data` |
| One-shot final claim | `protocol.evaluate_final` | `final evaluation already claimed; preserve partial results and investigate interruption` |
| Selection rule | `protocol._selection_winner` | `selected program violates the fixed selection rule` |

## 15. Outside the hash-pinned core

These files are not in `CORE_FILES`, so they carry full docstrings and comments.

| File | Purpose |
| --- | --- |
| `reproduce.py` | Runs the protocol checks, offline verification, figures and tests in sequence |
| `explain_decisions.py` | Checks assignment traces and locates the first decision that differs from Best Fit |
| `plot_results.py` | Builds the four CSV tables and both report figures from the archived results |
| `results.py` | Offline verifier. Rebuilds every prompt from its recorded parents, checks it against the hash saved at generation, repacks candidates, re-derives all selections and reproduces the report's numbers. `--budget 60`, `--budget 200`, `--final60`, `--history`, `--all-search`, `--verify-final60-data` |
| `audit_and_cost.py` | Summarises audited matches, per-phase timing and end-to-end cost from a finished study, without touching held-out data |
| `replay_archive.py` | Paired, fixed-stream re-evaluation of the archived 1,200 proposals under different screening policies. No API |
| `replay_probe_counts.py` | Replays six saved streams with no screen, 32 probes and 128 probes |
| `scripts/run_study.py` | Checks or starts a new replicate of the frozen 60- or 200-step study |
| `scripts/prepare_data.py` | Regenerates the data suite and prints a per-split summary |
| `scripts/fetch_or3_source.py` | Downloads and checksums the pinned upstream notebook, never executing it |
| `tests/` | 11 test modules covering the language, packing and data, search, screening, ledger, protocol, prompts and providers, the milestone path, provider-failure stop behaviour and final report exports |

## 16. Reproduce the published numbers

For the full workflow, follow the [environment and reproduction instructions](README.md#environment-and-one-command-verification). The following commands run individual numerical checks.

```sh
cd code
python -B results.py --budget 60
python -B results.py --budget 200
python -B results.py --final60
python -B results.py --history
```

These verify the saved evidence offline and need no API key. The optional paid replication procedure is in
[README.md](README.md#optional-new-paid-replicate).
