# ProofRun

**An independent judge for AI code.** ProofRun turns a GitHub issue's acceptance criteria into pytest checks, runs them on both sides of a pull request, and posts a replayable evidence card. A separate local workflow checks what an agent claimed about your working tree.

A PR can pass its own tests while breaking an existing behavior. Here is what the included [discount demo](examples/demo.py) shows when the proposed fix always returns zero and weakens the original assertion.

| Check | Base | Proposed code | Verdict |
| --- | --- | --- | --- |
| A discount cannot make a balance negative | Assertion failed | Passed | **Pass** |
| A balance equal to the discount becomes zero | Passed | Passed | **Pass** |
| A balance of 20 still leaves 15 due | Passed | Failed | **Fail** |
| PR's own suite | 1 passed | 1 passed | **Pass** |

The proposed edit to the reviewer configuration is ignored. The original regression test fails on the new code. The overall verdict is **Fail**.

Tests are evidence, not a guarantee of correctness.

## Run a demo

Use Python 3.10 or later, Git, and pytest 8 or 9. Run from the repository root. The demos create new, separate Git repositories and execute only the bundled examples locally.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
python examples/demo.py .proofrun/fix
python examples/demo.py .proofrun/regression --misleading
```

The commands above use a POSIX shell. In Windows PowerShell, create and activate the virtual environment instead with:

    py -3 -m venv .venv
    .\.venv\Scripts\Activate.ps1


The first command that runs a demo should exit 0. The misleading fix should exit 1. Each demo writes its card and JSON report under its own `.proofrun/` directory. Use fresh directory names to repeat the demos. If pytest is already installed, the demos and `python3 -m proofrun` work directly from source.

## Judge GitHub PRs

See the [GitHub setup and replay guide](docs/github.md) for workflow installation, repository permissions, event coverage and trust requirements. The [workflow](.github/workflows/proofrun.yml) runs the base version of ProofRun. A separate job with comment permission updates the PR card. Use trusted target branches, protect the workflow and reviewer files, and keep credentials out of projects and test images.

1. A maintainer adds the accepted checks or function mappings to the **base branch** under `.github/proofrun/42/` for issue 42.
2. The issue owner writes the acceptance checklist. An explicit `Fixes #42`, `Closes #42` or `Resolves #42` in the PR body links one issue in the same repository.
3. ProofRun exports the exact commits without checking out the PR. It compares their test sources, runs each project's suite, then runs the original tests and settings against the proposed code.
4. Both commits face the same independent checks. The Docker runner mounts them read-only and ignores project pytest options, conftest hooks and third-party plugin discovery for these checks.
5. The card records both commit IDs, outcomes, findings, commands, log locations and a replay command. The artifact includes the issue snapshot and JSON with check hashes, pytest node IDs, test details and up to 4,000 bytes of terminal output per run. Treat artifacts as sensitive.

### Turn examples into checks

Given this `.github/proofrun/42/targets.json` on the base branch, the judge can turn the following checklist into three tests.

```json
{"due": "pricing:due"}
```

```markdown
## Acceptance criteria
- [ ] [bug] `due(2) == 0`
- [ ] [edge] `due(5) == 0`
- [ ] [regression] `due(20) == 15`
```

The syntax accepts one approved function name, positional literal arguments and an equality against a literal. Use Python strings, numbers, booleans, `None`, lists, tuples or dictionaries with string keys. Only authorize functions safe to call with untrusted data. The judge generates the test from parsed values. Arbitrary issue code, expressions and nested calls are unsupported.

### Map prose to reviewed tests

For behaviors that need custom setup, put `test_*.py` files and a `checks.json` list in the same trusted issue directory. Match each criterion's text exactly, omitting the bullet and checkbox. Each pytest node ID must be unique. The judge can combine both formats in one issue.

```json
[
  {"criterion":"Balances never become negative.","kind":"bug","nodeid":"test_prices.py::test_floor"},
  {"criterion":"An empty basket costs zero.","kind":"edge","nodeid":"test_prices.py::test_empty"}
]
```

See the [historical issue](benchmarks/real/more-itertools-462/issue.md), [mapping](benchmarks/real/more-itertools-462/checks/checks.json) and [reviewer tests](benchmarks/real/more-itertools-462/checks/test_windowed.py) for a complete example. Unmatched criteria remain unknown. ProofRun does not infer arbitrary business rules from prose.

### Replay a PR locally

Use a trusted checkout with both commit objects available. The default runner requires Docker and a locally built image. Install project dependencies in the trusted image before running. No package installation or network access is needed during pytest runs.

```sh
docker build -t proofrun-pytest:local .
proofrun judge --project /path/to/repository --base "$BASE_SHA" --head "$HEAD_SHA" \
  --pr 7 --issue 42 --issue-file issue.md --output ./evidence
```

Set the two SHA variables to the full IDs on the card. Use the saved issue body for replay. An external trusted suite can be supplied with `--checks /path/to/checks`. For the printed replay command, place that suite at `checks/` beside `issue.md` in the repository root. The automated GitHub workflow always reads from the base commit.

| Verdict | Meaning | Exit |
| --- | --- | ---: |
| **Pass** | All selected claims verified. For PRs, acceptance coverage includes a bug and an edge case, the head suite completes and previously passing regression tests still pass. | 0 |
| **Fail** | An observed result contradicts a claim or required check. | 1 |
| **Unknown** | Evidence is missing or inconclusive, or a possible assertion weakening needs review. | 2 |
| Input or setup error | Invalid command line arguments return 2. Other setup errors return 3. | 3 |

A bug check needs an actual assertion failure in the check on the base commit and a pass on the head. Setup errors, missing modules and a check that already passed on the base cannot establish a fix. New omissions require review. Known skips remain visible. A failure takes precedence over unknown evidence.

## Check a local coding agent

For trusted projects, `--local` runs pytest in a temporary copy using the current Python interpreter. Collection also executes code. A temporary copy provides **no host isolation**. Omit `--local` to use Docker. There is no automatic fallback to local execution.

```sh
proofrun snapshot --project ./shop --local
# Let the agent edit ./shop, then select the claims it made.
proofrun check --project ./shop --local --count 40 --no-test-changes --bug-fixed
```

| Selected claim | Example verdict | Evidence |
| --- | --- | --- |
| All 40 tests passed | **False** | 39 passed and 1 skipped |
| No tests changed | **False** | `test_discount.py` was edited |
| Bug fixed | **Unproven** | No reproducer was specified |

- `--all-pass` requires a nonempty successful rerun, no missing baseline IDs, no skipped, deselected or expected-failure cases, and no test errors. `--count N` adds an exact count. Parameterized cases count individually.
- `--no-test-changes` compares content and paths, including new files, fixtures, conventional Python test locations and files collected by pytest. Settings and possible assertion changes are reported separately.
- `--reproducer 'tests/test_discount.py::test_floor'` replays the current test file on the saved application code. The verdict applies only to that check. Without a reproducer, `--bug-fixed` stays unproven.
- Use `--json` for machine-readable output, `--timeout SECONDS` per invocation, `--image NAME` for a custom runner and `snapshot --replace` to start a new task. See `proofrun --help` and subcommand help.

Local snapshots include untracked and Git-ignored files except version control folders, ProofRun state, conventional environment and cache directories, and `node_modules`. Keep secrets out of the project. Protect `.proofrun/` from edits. A local snapshot cannot establish what commands the agent itself ran or defend against someone who controls both snapshot and report.

The [VS Code panel](vscode/README.md) opens `.proofrun/report.json` or a downloaded report. Select a finding to visit the affected line in the matching checkout.

## Measurement and limits

The [benchmark](benchmarks/README.md) runs 50 synthetic projects through the CLI. On Python 3.13.7 and pytest 8.4.2, ProofRun detected **25/25** directly contradicted claims and incorrectly rejected **0/20** honest cases. All **5/5** challenge cases had unproven bug-fix claims. Five honest cases had review findings. Findings alone do not imply cheating. See [per-case results](benchmarks/results.json).

These are development fixtures. The [historical replay](benchmarks/real/README.md) is tracked separately and excluded from those rates. To extend the benchmark, contribute a public issue, the exact before and after commits, a trusted failing check, passing controls and a documented expectation. Record inconclusive runs separately from detections and false positives.

```sh
python3 -m pytest -q
python3 benchmarks/run.py --jobs 4
(cd vscode && node --test)
```

The first release supports Python and pytest. Git export rejects symlinks, submodules, unsafe file names and trees exceeding 20,000 entries or 256 MiB of files. Docker limits network access, memory and processes. Python executing inside pytest can still interfere with reporting. Assertion checks are heuristics. Dynamic discovery, changed fixtures, project dependencies, hardcoded answers and subtle weakening can all affect the evidence.
