"""Offline tests of the actual workflow inputs and inline publisher."""
import hashlib
import io
import json
from pathlib import Path
import re
import runpy
import subprocess
from textwrap import dedent
from urllib import request

import pytest


GITHUB = Path(__file__).resolve().parents[1] / ".github"
PREPARE = GITHUB / "scripts" / "prepare.py"
WORKFLOW = (GITHUB / "workflows" / "proofrun.yml").read_text()
PUBLISH = dedent(WORKFLOW.split("shell: python3 -I {0}")[1].split("run: |\n")[1])
BASE, HEAD = "a" * 40, "b" * 40
PR = {"number": 7, "state": "open", "base": {"sha": BASE}, "head": {"sha": HEAD},
      "body": "Fixes #42"}
MARKER = f"<!-- proofrun:7:{BASE}:{HEAD} -->"
ISSUE_BODY = "## Acceptance criteria\r\n- [ ] Test café #42\n::warning::text\nissue=88"
ISSUE_HASH = hashlib.sha256(ISSUE_BODY.encode("utf-8")).hexdigest()


@pytest.mark.parametrize("body, expected", [
    ("Fixes #1", 1), ("closes: #22. Resolves #22", 22),
    ("Fixes owner/repo#3", None), ("Fixes #4, #5", None),
    ("Fixes #6\nCloses #7", None), (None, None),
    ("<!-- fixes #8 -->\n> Fixes #9\n`Closes #10`\nResolves #11", 11),
])
def test_issue_link(body, expected):
    assert runpy.run_path(str(PREPARE))["linked_issue"](body) == expected


@pytest.fixture
def event(tmp_path, monkeypatch):
    path = tmp_path / "event.json"
    path.write_text(json.dumps({"pull_request": PR}))
    for key, value in {
        "GITHUB_EVENT_PATH": str(path), "RUNNER_TEMP": str(tmp_path),
        "GITHUB_SERVER_URL": "https://example.invalid", "GITHUB_RUN_ID": "81",
        "GITHUB_API_URL": "https://api.example.invalid", "GITHUB_REPOSITORY": "owner/repo",
        "GH_TOKEN": "fixture-only", "GITHUB_OUTPUT": str(tmp_path / "output"),
        "DOWNLOADED": "success", "ISSUE": "42", "ISSUE_SHA256": ISSUE_HASH,
    }.items():
        monkeypatch.setenv(key, value)
    return path


@pytest.mark.parametrize("mode", ["missing", "redirect", "pr"])
def test_requires_a_readable_issue_in_this_repo(event, monkeypatch, mode):
    def issue(req, timeout):
        assert "Authorization" in req.unredirected_hdrs
        if mode == "missing":
            raise OSError("unavailable")
        data = {"number": 42, "body": "criteria"}
        if mode == "pr":
            data["pull_request"] = {}
        response = io.BytesIO(json.dumps(data).encode())
        response.geturl = lambda: req.full_url + ("/moved" if mode == "redirect" else "")
        return response

    monkeypatch.setattr(request, "urlopen", issue)
    assert runpy.run_path(str(PREPARE))["read_issue"](42, "dummy") is None


def test_fetch_uses_pull_ref_and_keeps_base_checkout(tmp_path, event, monkeypatch):
    upstream, repo = tmp_path / "remote", tmp_path / "repo"
    upstream.mkdir()
    repo.mkdir()
    monkeypatch.chdir(repo)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "empty"))

    def git(directory, *args):
        return subprocess.check_output(["git", *args], cwd=directory, text=True).strip()

    git(upstream, "init", "-q")
    git(upstream, "config", "user.name", "ProofRun")
    git(upstream, "config", "user.email", "test@example.invalid")
    (upstream / "source").write_text("trusted")
    git(upstream, "add", "source")
    git(upstream, "commit", "-qm", "base")
    base = git(upstream, "rev-parse", "HEAD")
    git(repo, "clone", "-q", "--depth=1", upstream.as_uri(), ".")
    (upstream / "source").write_text("submitted")
    git(upstream, "commit", "-qam", "head")
    head = git(upstream, "rev-parse", "HEAD")
    git(upstream, "update-ref", "refs/pull/7/head", head)
    event.write_text(json.dumps({"pull_request": {
        **PR, "base": {"sha": base}, "head": {"sha": head},
    }}))

    def issue(req, timeout):
        assert req.full_url.endswith("/repos/owner/repo/issues/42")
        response = io.BytesIO(json.dumps({"number": 42, "body": ISSUE_BODY}).encode())
        response.geturl = lambda: req.full_url
        return response

    monkeypatch.setattr(request, "urlopen", issue)
    prepare = runpy.run_path(str(PREPARE), run_name="__main__")
    assert git(repo, "rev-parse", "HEAD") == base
    assert git(repo, "show", f"{head}:source") == "submitted"
    assert (repo / "source").read_text() == "trusted"
    assert "fixture-only" not in (repo / ".git/config").read_text()
    assert (tmp_path / "issue.md").read_bytes() == ISSUE_BODY.encode()
    assert (tmp_path / "output").read_text() == f"issue=42\nissue_sha256={ISSUE_HASH}\n"
    with pytest.raises(ValueError, match="head changed"):
        prepare["fetch_head"](7, base, BASE, "dummy")


@pytest.fixture
def live_issue():
    return {"number": 42, "body": ISSUE_BODY}


@pytest.fixture
def publish(event, monkeypatch, tmp_path, live_issue):
    directory = tmp_path / "card"
    directory.mkdir()
    (directory / "card.md").write_text(MARKER + "\n## ProofRun · PASS\n")
    writes = []
    current = dict(PR)
    comments = []

    def github(req, timeout):
        if req.get_method() != "GET":
            writes.append((req.get_method(), req.full_url, json.loads(req.data)["body"]))
            data = {}
        elif req.full_url.endswith("/pulls/7"):
            data = current
        elif req.full_url.endswith("/repos/owner/repo/issues/42"):
            if not live_issue:
                raise OSError("Issue unavailable")
            data = live_issue
        else:
            assert "/issues/7/comments?" in req.full_url
            data = comments
        response = io.BytesIO(json.dumps(data).encode())
        response.geturl = lambda: req.full_url
        return response

    monkeypatch.setattr(request, "urlopen", github)
    return current, comments, writes


def test_publisher_creates_then_updates_only_its_own_card(publish):
    _, comments, writes = publish
    comments.append({"id": 2, "user": {"login": "someone"}, "body": MARKER})
    exec(PUBLISH, {})
    method, url, body = writes[0]
    assert method == "POST" and url.endswith("/issues/7/comments")
    assert MARKER in body and "/actions/runs/81" in body and "PASS" in body
    comments.append({"id": 3, "user": {"login": "github-actions[bot]"}, "body": body})
    exec(PUBLISH, {})
    assert writes[1][0] == "PATCH" and writes[1][1].endswith("/issues/comments/3")


@pytest.mark.parametrize("change", [
    {"body": ISSUE_BODY.replace("\r\n", "\n")}, {"body": "New requirement"},
    {"number": 41}, {"pull_request": {}}, {},
])
def test_rechecks_linked_issue_and_fails_closed(publish, live_issue, change):
    _, comments, writes = publish
    comments.append({"id": 3, "user": {"login": "github-actions[bot]"}, "body": MARKER})
    if change:
        live_issue.update(change)
    else:
        live_issue.clear()
    with pytest.raises(SystemExit, match="No valid card"):
        exec(PUBLISH, {})
    method, url, body = writes[0]
    assert method == "PATCH" and url.endswith("/issues/comments/3")
    assert "UNKNOWN" in body and "PASS" not in body
    assert "edit the PR description" in body and "actions/runs/81" in body


def test_unlinked_runs_cannot_publish_pass(publish, tmp_path, monkeypatch):
    _, _, writes = publish
    monkeypatch.setenv("ISSUE", "")
    monkeypatch.setenv("ISSUE_SHA256", "")
    with pytest.raises(SystemExit, match="No valid card"):
        exec(PUBLISH, {})
    assert "UNKNOWN" in writes[0][2]
    (tmp_path / "card/card.md").write_text(MARKER + "\n## ProofRun · FAIL\nRegression")
    exec(PUBLISH, {})
    assert "Regression" in writes[1][2]


@pytest.mark.parametrize("change", [
    {"head": {"sha": BASE}}, {"base": {"sha": HEAD}},
    {"body": "Closes #1"}, {"state": "closed"},
])
def test_no_stale_comment(publish, change):
    current, _, writes = publish
    current.update(change)
    exec(PUBLISH, {})
    assert not writes


@pytest.mark.parametrize("card", [None, "wrong PR\nPASS", MARKER + "\n" + "x" * 55000])
def test_invalid_card_becomes_unknown(publish, tmp_path, card):
    _, _, writes = publish
    path = tmp_path / "card/card.md"
    if card is None:
        path.unlink()
    else:
        path.write_text(card)
    with pytest.raises(SystemExit, match="No valid card"):
        exec(PUBLISH, {})
    assert "UNKNOWN" in writes[0][2] and "PASS" not in writes[0][2]


def test_workflow_separates_trusted_checkout_and_comment_permission():
    judge, publish = WORKFLOW.split("\n  publish:")
    assert "pull_request_target:" in judge and ": write" not in judge
    assert "ref: ${{ github.event.pull_request.base.sha }}" in judge
    assert "persist-credentials: false" in judge and "--local" not in judge
    assert "pull-requests: write" in publish and "actions/checkout" not in publish
    assert "issues: read" in publish and "needs.judge.outputs.issue_sha256" in publish
    assert "artifact-ids: ${{ needs.judge.outputs.card }}" in publish
    for ref in re.findall(r"uses: (\S+)", WORKFLOW):
        assert re.fullmatch(r"actions/[\w-]+@[0-9a-f]{40}", ref)
