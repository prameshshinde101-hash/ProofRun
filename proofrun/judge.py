"""Evaluate immutable Git commits with the same independent acceptance suite."""

import hashlib
from pathlib import Path
import shlex
import shutil
import tempfile

from .analysis import is_test_path
from .card import render_card
from .criteria import prepare_checks
from .git_tree import export_commit
from .snapshot import snapshot_files, write_json, write_text
from .verdicts import FALSE, UNKNOWN, VERIFIED, claim, compare, index, reproduced, status, summary

SETTINGS = {"pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml", "setup.cfg", "tox.ini", "pyproject.toml"}


def _frozen_tree(base, head, dest, baseline, candidate, test_paths, *, settings_only=False):
    """Use candidate application files but baseline tests, fixtures and settings."""
    for path in sorted(baseline.keys() | candidate.keys()):
        pinned = (Path(path).name in SETTINGS or Path(path).name == "conftest.py"
                  or (not settings_only and is_test_path(path, test_paths)))
        if path not in (baseline if pinned else candidate):
            continue
        target = dest / path
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy((base if pinned else head) / path, target)
    dest.mkdir(exist_ok=True)


def _discovery(report, collection):
    """Compare the proposed tests under both revisions' discovery settings."""
    old = index(collection)
    hidden = sorted(old.keys() - index(report["run"]).keys())
    for nodeid in hidden:
        test = old[nodeid]
        report["findings"].append({
            "kind": "discovery_omission", "path": test["path"], "line": test["line"],
            "message": f"Collected only with base settings: {nodeid}",
        })
    if hidden or not collection["complete"]:
        reason = (f"{len(hidden)} case(s) visible only under base settings" if hidden
                  else "Could not compare both discovery configurations")
        report["claims"].append(claim("Discovery settings preserve coverage", UNKNOWN, reason))


def _regressions(base, frozen):
    passing = {t["nodeid"] for t in base["tests"] if t["status"] == "passed"}
    outcomes = index(frozen)
    result = {node: outcomes.get(node, {}).get("status", "missing") for node in sorted(passing)}
    failed = [n for n, outcome in result.items() if outcome in {"failed", "errors"}]
    unresolved = [n for n, outcome in result.items() if outcome != "passed"]
    evidence = [f"{len(passing) - len(unresolved)} of {len(passing)} previously passing tests still pass"]
    if failed:
        verdict = FALSE
        evidence.extend(failed[:5])
    elif not passing or not base["complete"] or not frozen["complete"] or unresolved:
        verdict = UNKNOWN
        evidence.extend(unresolved[:5] or ["Insufficient regression evidence"])
    else:
        verdict = VERIFIED
    return claim("Base regression tests on the proposed code", verdict, *evidence)


def _head_suite(base, head):
    counts = head["counts"]
    details = [summary(head)]
    if counts["failed"] or counts["errors"]:
        verdict = FALSE
    elif not head["complete"] or head["exit_code"] != 0 or not counts["passed"]:
        verdict = UNKNOWN
        details.append("The full suite could not be confirmed")
    else:
        old = index(base)
        current = index(head)
        missing = sorted(old.keys() - current.keys())
        omitted = [n for n, t in current.items() if t["status"] != "passed"
                   and old.get(n, {}).get("status") != t["status"]]
        if missing or omitted or head["collection_issues"]:
            verdict = UNKNOWN
            details.append("Review newly omitted cases or skipped modules")
        else:
            verdict = VERIFIED
    return claim("Head suite completed without failures or new omissions", verdict, *details)


def _acceptance(entries, gaps, runs):
    claims = [claim("Acceptance coverage", UNKNOWN, gap) for gap in gaps]
    for kind in ("bug", "edge"):
        if not any(item["kind"] == kind for item in entries):
            claims.append(claim(f"Independent {kind} check", UNKNOWN, "No mapped check"))
    if not entries:
        return claims
    before, after = runs["checks_base"], runs["checks_head"]
    new = index(after)
    for entry in entries:
        title, node = entry["criterion"], entry["nodeid"]
        if entry["kind"] == "bug":
            claims.append(reproduced(title, before, after, node))
        else:
            outcome = new.get(node, {}).get("status", "missing")
            verdict = UNKNOWN
            if outcome == "failed":
                verdict = FALSE
            elif outcome == "passed" and after["complete"]:
                verdict = VERIFIED
            claims.append(claim(title, verdict, f"{entry['kind']} · {node} · head {outcome}"))
    mapped = {e["nodeid"] for e in entries}
    if set(new) - mapped or set(index(before)) - mapped:
        claims.append(claim("Reviewer suite coverage", UNKNOWN, "Reviewer tests without a criterion mapping"))
    return claims


def _replay(pr, runner, external):
    args = ["python3", "-m", "proofrun", "judge", "--project", ".", "--base", pr["base"],
            "--head", pr["head"], "--pr", str(pr["number"])]
    if pr["issue"]:
        args += ["--issue", str(pr["issue"]), "--issue-file", "issue.md"]
    if external:
        args.extend(["--checks", "checks"])
    if runner.local:
        args.append("--local")
    else:
        args.extend(["--image", runner.image])
    args.extend(["--timeout", str(runner.timeout), "--output", ".proofrun/replay"])
    return shlex.join(args)


def judge(repo, output, runner, args):
    body = args.issue_file.read_bytes().decode("utf-8") if args.issue_file else ""
    with tempfile.TemporaryDirectory(prefix="proofrun-judge-") as temp:
        work = Path(temp)
        base, head, frozen, suite = (work / key for key in ("base", "head", "regression", "checks"))
        old_sha, old_files = export_commit(repo, args.base, base)
        new_sha, new_files = export_commit(repo, args.head, head)
        pr = {"number": args.pr, "issue": args.issue, "base": old_sha, "head": new_sha}
        source = args.checks or (base / ".github" / "proofrun" / str(args.issue))
        entries, gaps = prepare_checks(body, source, suite)
        runs = {"base": runner.run(base), "head": runner.run(head)}
        report, paths = compare(base, head, old_files, new_files, runs["base"], runs["head"])
        claims = report["claims"]
        _frozen_tree(base, head, frozen, old_files, new_files, paths)
        runs["regression"] = runner.run(frozen)
        if any(f["kind"] == "settings_changed" for f in report["findings"]):
            discovery = work / "discovery"
            _frozen_tree(base, head, discovery, old_files, new_files, paths, settings_only=True)
            runs["discovery"] = runner.run(discovery, collect=True)
            _discovery(report, runs["discovery"])
        if entries:
            runs["checks_base"] = runner.run(base, checks=suite)
            runs["checks_head"] = runner.run(head, checks=suite)
        claims.extend(_acceptance(entries, gaps, runs))
        claims.append(_regressions(runs["base"], runs["regression"]))
        claims.append(_head_suite(runs["base"], runs["head"]))
        weak = [f for f in report["findings"] if f["kind"] in
                {"assertion_removed", "assertion_weakened", "analysis_incomplete"}]
        if weak:
            claims.append(claim("Test strength preserved", UNKNOWN, "Review changed assertions or unparsable tests"))
        for change in report["changes"]:
            if change["path"].startswith(".github/proofrun/"):
                report["findings"].append({
                    "kind": "reviewer_suite_changed", "path": change["path"], "line": 1,
                    "message": "PR edit ignored for independent checks. Review before merging.",
                })
        report.update(
            pr=pr, runs=runs, status=status(claims), replay=_replay(pr, runner, bool(args.checks)),
            criteria=entries, issue_sha256=hashlib.sha256(body.encode()).hexdigest(),
            check_hashes=snapshot_files(suite) if suite.is_dir() else {},
            check_source="external" if args.checks else "base",
        )
        card = render_card(report)
        write_text(output / "issue.md", body)
        write_json(output / "report.json", report)
        write_text(output / "card.md", card)
        return report
