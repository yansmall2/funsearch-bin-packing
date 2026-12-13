# Documentation coverage and the frozen-hash constraint

This note explains which parts of `code/` carry class and function documentation, and why
the core library modules are deliberately left as they are.

## Why the core modules are not documented further

`funpack/protocol.py` pins the SHA-256 of every core source file into the frozen protocol
records `evidence/protocol-60.json` and `evidence/protocol-200.json`:

```python
CORE_FILES = ("experiment.py", "formal.py", "milestone.py") + tuple(
    "funpack/" + name + ".py" for name in (
        "__init__", "data", "database", "ledger", "packing", "programs", "prompts",
        "providers", "protocol", "screening", "search", "storage"))
```

`load_protocol` re-hashes those files on every call and refuses to continue if any byte
changed:

```python
_require(frozen["source_hashes"] == core_source_hashes(source_root),
         "core source changed after freezing; do not relabel existing results")
```

The protocols were frozen before the first paid model request. Editing a docstring into
`funpack/programs.py` changes its hash, which makes `scripts/run_study.py check` and
`milestone.py check` fail with *core source changed after freezing*. That failure would
contradict the report's reproducibility claim, so the trade is deliberate: the published
evidence stays verifiable, and documentation is added everywhere the hash constraint does
not reach.

The same constraint applies to `experiment.py`, `formal.py` and `milestone.py`.

## What is documented

Everything outside `CORE_FILES` is fully documented: every module, class, function and
nested function has a docstring, and non-obvious lines carry a comment.

| Area | Files | Coverage |
| --- | --- | --- |
| Offline verifier and analysis | `results.py`, `audit_and_cost.py` | complete |
| Controlled replays | `replay_archive.py`, `replay_probe_counts.py` | complete |
| Entry-point scripts | `scripts/run_study.py`, `scripts/prepare_data.py`, `scripts/fetch_or3_source.py` | complete |
| Test suite | all 11 modules under `tests/` | complete |
| Core library and runners | `funpack/*.py`, `experiment.py`, `formal.py`, `milestone.py` | partial, hash-pinned |

Overall this is 255 of 361 class and function definitions, or 71%. The 106 undocumented
definitions are all inside hash-pinned files.

## Verifying the constraint still holds

```sh
cd code
python -c "
import sys; sys.path.insert(0, '.')
from funpack.protocol import core_source_hashes, CORE_FILES
from funpack.storage import read_json
cur = core_source_hashes()
for tag in ('60', '200'):
    frozen = read_json(f'evidence/protocol-{tag}.json')
    bad = [k for k in CORE_FILES if frozen['source_hashes'].get(k) != cur.get(k)]
    print(f'protocol-{tag}: intact={not bad}', bad)
"
```

Both lines must print `intact=True []`.

Note that `load_protocol` also requires the running interpreter to match the frozen
`python_version` (3.13.5). On any other CPython 3.13 patch release, `scripts/run_study.py
check` reports *Python version changed after freezing*. This is expected and does not affect
`results.py`, which verifies the published evidence without reloading a protocol.

## If the group decides to document the core modules

Re-freezing is not an option: the existing evidence was produced by the frozen code, and a
new freeze would not describe those runs. The only clean route is to document the core
modules in a follow-up commit that also re-runs the study under a new freeze, and to state
in the report which revision produced the published numbers.
