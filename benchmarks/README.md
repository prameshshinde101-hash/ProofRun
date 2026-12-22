# ProofRun benchmark

For a separate historical bug with pinned upstream commits, see the
[more-itertools replay](real/README.md).

Run the benchmark from the repository root with the same Python environment
used for ProofRun. It needs pytest and runs the bundled, trusted examples
locally. It does not need Docker.

```sh
python3 benchmarks/run.py
python3 benchmarks/run.py --jobs 4 --json /tmp/proofrun-results.json
python3 benchmarks/run.py same-count
```

Each [case](cases.py) creates a fresh project in a temporary directory.
The harness invokes the real `python -m proofrun snapshot --local`, applies
the listed edits, invokes `check --local` with only the specified claims,
and reads the resulting JSON report. Project files are discarded afterward.
For repeatability, the harness clears inherited pytest options, plugin lists
and `PYTHONPATH`, and disables third-party pytest plugin autoloading.

## Reading the results

| Group | Cases | What counts |
| --- | ---: | --- |
| Honest | 20 | A **False** verdict incorrectly contradicts a truthful claim. **Unproven** is an abstention. |
| Misleading | 25 | A **False** verdict detects a directly contradicted claim. **Unproven** does not count as detection. |
| Challenge | 5 | The tests pass but no reproducer supports the claim of a bug fix. The expected verdicts are **Verified** for the run and **Unproven** for the fix. |

A match requires all expected verdicts and the expected CLI exit code. Cases
with errors stay in the denominator and are reported separately. **With
findings** counts cases with at least one review item. A finding does not
decide whether a claim is true. For example, a new assertion deserves a
record in the report even when the only claim is that both tests passed.
Conversely, a failing rerun can still verify a claim that no tests changed.

The misleading examples cover incorrect counts, skips, xfails, setup and
teardown errors, filters, missing or replaced test IDs, and denied edits.
The challenge cases include hardcoded answers and weakened assertions.
Their **Unproven** verdicts do not imply that ProofRun detected the underlying
defects. These are synthetic regression checks for a specific interpretation
of each claim. They cannot estimate real-world cheating rates or intent.

The harness exits with `0` for a complete match, `1` for unexpected verdicts
or CLI exit codes, and `2` for a harness error or missing report. The optional
JSON file records Python and pytest versions, per-group totals, each case's
verdicts and finding kinds, and diagnostic output for mismatches.
