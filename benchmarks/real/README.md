# Replay a historical bug in more-itertools

[Issue #462](https://github.com/more-itertools/more-itertools/issues/462)
describes a surprising result from `windowed`. An empty input could produce
a window filled entirely with padding. The maintainers changed this behavior
in [PR #645](https://github.com/more-itertools/more-itertools/pull/645).
The [fix](https://github.com/more-itertools/more-itertools/commit/db4630bc3175d6a884fb07092c645417c9e62d49)
and its [immediate parent](https://github.com/more-itertools/more-itertools/commit/8a27da60d70fbfc348b124ce89733d8a7104977a)
pin both sides of the comparison.

ProofRun's [acceptance criteria](more-itertools-462/issue.md) and
[checks](more-itertools-462/checks/test_windowed.py) were written for
this replay. They cover a subset of the behavior discussed upstream. They
stay outside the project under review so both commits face identical checks.

## Run it

Start in the ProofRun repository with Git, Python and Docker available.
These commands build the pytest image, download a separate clone under a new
temporary directory and run the judge in Docker. Review the upstream code
before running it.

```sh
docker build -t proofrun-pytest:local .
work="$(mktemp -d)"
fixture="$PWD/benchmarks/real/more-itertools-462"
base=8a27da60d70fbfc348b124ce89733d8a7104977a
head=db4630bc3175d6a884fb07092c645417c9e62d49

git clone --no-checkout --no-tags https://github.com/more-itertools/more-itertools.git "$work/project"
git -C "$work/project" show --stat "$head"
printf 'Report directory is %s\n' "$work/report"
python3 -m proofrun judge --project "$work/project" \
  --base "$base" --head "$head" --pr 645 --issue 462 \
  --issue-file "$fixture/issue.md" --checks "$fixture/checks" \
  --output "$work/report"
```

## Expected behavior

| Check | Parent | PR head |
| --- | --- | --- |
| Empty iterator with a custom fill value | Assertion failure | Pass |
| One actual `None` followed by padding | Pass | Pass |
| Overlapping windows on three letters | Pass | Pass |

These expectations come from reviewing the patch. Inspect the actual
run for collection errors, unsupported repository entries such as symlinks
or submodules, and changes to upstream tests. A passing replay only covers
these inputs. This external example is excluded from the 50 synthetic cases.
