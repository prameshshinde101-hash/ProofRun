# Judging GitHub pull requests

The [ProofRun workflow](../.github/workflows/proofrun.yml) posts one evidence card per PR. New pushes and edits refresh the comment. A green workflow requires a **PASS**. Both **FAIL** and **UNKNOWN** leave the workflow red, so read the verdict before diagnosing a regression.

## Set up a repository

1. Put the workflow, `.github/scripts/prepare.py`, the `proofrun/` package and the root `Dockerfile` on the default branch. Keep those files on every trusted branch that accepts PRs. Protect these branches and reviewer checks with required reviews. Only enable this workflow if all possible PR target branches are trusted.
2. Enable GitHub Actions on GitHub-hosted Ubuntu runners. The workflow needs Python 3.10 or later on the host and Docker. It uses the built-in token with separate job permissions. Repository policy must allow PR comments.
3. Include runtime and test dependencies in the trusted image. The workflow feeds Docker only the base Dockerfile, with no build context. Install dependencies during the build. Test containers have networking disabled.
4. Write the issue's acceptance criteria as a Markdown checklist. For issue 42, a maintainer puts the reviewed mapping in `.github/proofrun/42/checks.json` and its pytest files alongside it on the target branch **before** judging the fix. See the [project guide](../README.md) for the mapping format.

```markdown
## Acceptance criteria
- [ ] A discount larger than the subtotal leaves a zero balance.
- [ ] An empty basket remains at zero.
```

In the PR body, write `Fixes #42`, `Closes #42` or `Resolves #42`. Use one explicit issue number in this repository. The workflow reads the issue body as data. It does not run code from an issue. Multiple distinct closing references, a missing link, an unreadable issue or a link to another PR leave acceptance unproven. Regression checks still run.

Just before posting, the publisher reads the linked issue again. It compares the SHA-256 digest of its UTF-8 body, including line endings, with the digest recorded when the judge took the snapshot. If the issue changed or the publisher cannot verify it, the comment shows **UNKNOWN** and the publisher job fails. Check the issue, then edit the PR description or push a commit to request fresh evidence. Later issue edits alone do not trigger a run.

## Read and replay the evidence

Open **Workflow run and evidence artifacts** on the card. The artifact names include the run attempt. Download the corresponding `proofrun-evidence-*` archive within 14 days. It contains the judge's console output and, when available, the JSON report with test details and log tails plus the issue snapshot. `proofrun-card-*` contains only the rendered Markdown.

For a replay, use a clean clone and the full commit IDs shown on the card. For example, fetch PR 7 and compare its fetched ID with the recorded head.

```sh
git fetch --no-tags origin refs/pull/7/head
git rev-parse FETCH_HEAD
```

If the PR moved, obtain the recorded head object separately. Once both commit IDs are available in the clone, check out only the trusted base. Build its runner with `docker build -t proofrun-pytest:local - < Dockerfile`.

When the replay command includes `--issue-file issue.md`, copy `evidence/issue.md` from the archive to the trusted checkout's root. If that path already exists, keep the snapshot outside the checkout and adjust the argument. Review the card's command and run it from the root. Keep the original checks and dependency versions. Mutable container tags can yield different rebuilds.

## Trust and limitations

- The [event](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request_target) covers opened, reopened, synchronized, edited and ready-for-review PRs. GitHub may suppress events for certain branch names. Editing only the linked issue or pushing only to the base does not trigger a new judgment. Edit the PR body or synchronize the PR for fresh evidence.
- Follow GitHub's [guidance for privileged PR workflows](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target). The judge has read access to repository contents and issues. It checks out the event base without persisted credentials. It fetches the PR ref as Git objects, verifies both commit IDs and runs project code inside disposable containers. Keep secrets out of the Dockerfile, project, issues and tests. Reports and logs may contain submitted text.
- The publisher can write PR comments and read issues. It runs without a checkout, accepts only this run's card artifact, checks the PR number, both commit IDs, heading and length, and rechecks the open PR's head, base and body before writing. It updates a marked comment from `github-actions[bot]` or creates one. Missing or invalid evidence produces an **UNKNOWN** fallback when the publisher can run. Token restrictions, canceled jobs and service failures can prevent a post.
- The workflow uses pinned releases of [checkout](https://github.com/actions/checkout/commit/3d3c42e5aac5ba805825da76410c181273ba90b1), [upload-artifact](https://github.com/actions/upload-artifact/commit/cf430e030ddbb5b0abf93d22962f4752f3646cd9) and [download-artifact](https://github.com/actions/download-artifact/commit/9000827ccba6bdab643e8b6fd33ac0654aef8333). Review updates before changing pins.
- Containers reduce exposure. They share the runner kernel, and malicious Python can interfere with a pytest process. Use disposable hosted runners. A passing result covers only the observed cases. The workflow runs in the base repository context, so a successful job alone does not establish a required status check on the PR head.
