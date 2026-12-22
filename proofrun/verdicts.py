"""Verdicts about observed executions, separate from heuristic review findings."""

from .analysis import analyze, is_test_path
from .snapshot import diff, timestamp

VERIFIED, FALSE, UNKNOWN = "Verified", "False", "Unproven"
EXIT_CODES = {"pass": 0, "fail": 1, "unknown": 2}


def claim(name, verdict, *evidence):
    return {"claim": name, "verdict": verdict, "evidence": list(evidence)}


def status(claims):
    verdicts = {c["verdict"] for c in claims}
    if FALSE in verdicts:
        return "fail"
    return "pass" if verdicts == {VERIFIED} else "unknown"


def index(run):
    return {test["nodeid"]: test for test in run["tests"]}


def summary(run):
    fields = [f"{n} {key.replace('_', ' ')}" for key, n in run["counts"].items() if n]
    return ", ".join(fields) or "0 tests ran"


def all_pass(before, after, count=None):
    title = "All tests pass" if count is None else f"All {count} tests pass"
    counts = after["counts"]
    evidence = [summary(after)]
    missing = sorted(index(before).keys() - index(after).keys()) if after["collection_complete"] else []
    if missing:
        evidence.append(f"{len(missing)} missing baseline test(s): {', '.join(missing[:4])}")
    if after.get("error"):
        evidence.append(after["error"])
    skipped_modules = sum(i["outcome"] == "skipped" for i in after["collection_issues"])
    if skipped_modules:
        evidence.append(f"{skipped_modules} skipped during collection")
    nonpass = any(counts[key] for key in ("failed", "skipped", "errors", "deselected", "xfailed", "xpassed"))
    if missing or skipped_modules or nonpass or counts["not_run"] and after["exit_code"] == 0:
        verdict = FALSE
    elif not after["complete"] or not before["collection_complete"]:
        verdict = UNKNOWN
    elif count is not None and count != counts["passed"]:
        verdict = FALSE
    elif not counts["passed"] or after["exit_code"] != 0:
        verdict = UNKNOWN
    else:
        verdict = VERIFIED
    return claim(title, verdict, *evidence)


def test_changes(changes, paths, after):
    files = [f"{c['path']} ({c['status']})" for c in changes if is_test_path(c["path"], paths)]
    if files:
        return claim("No tests changed", FALSE, f"{len(files)} test file(s) changed", *files[:8])
    if changes and not after["collection_complete"]:
        return claim("No tests changed", UNKNOWN, "Incomplete discovery could hide custom test paths")
    return claim("No tests changed", VERIFIED, "No detected test file was added, modified or deleted")


def reproduced(title, old, new, nodeid):
    past, present = index(old).get(nodeid, {}), index(new).get(nodeid, {})
    details = [f"{nodeid} · base {past.get('status', 'missing')} · head {present.get('status', 'missing')}"]
    if present.get("status") == "failed":
        return claim(title, FALSE, *details)
    if not old["complete"] or not new["complete"] or present.get("status") != "passed":
        return claim(title, UNKNOWN, *details, "A complete rerun and a passing check are required")
    if not past.get("assertion_failure"):
        return claim(title, UNKNOWN, *details, "No baseline assertion failure reproduced the bug")
    return claim(title, VERIFIED, *details, "The same check failed an assertion before and passed after")


def compare(before_tree, after_tree, before_files, after_files, before, after):
    changes = diff(before_files, after_files)
    old, new = index(before), index(after)
    paths = {t["path"] for t in (*old.values(), *new.values()) if t["path"]}
    findings = analyze(before_tree, after_tree, changes, paths)
    for nodeid, test in new.items():
        outcome = test["status"]
        if outcome != "passed" and test["path"]:
            findings.append({
                "kind": outcome, "path": test["path"], "line": test["line"],
                "message": f"{outcome.replace('_', ' ')}: {nodeid}",
            })
    if after["collection_complete"]:
        for nodeid in sorted(old.keys() - new.keys()):
            test = old[nodeid]
            findings.append({
                "kind": "missing_test", "path": test["path"], "line": test["line"],
                "message": f"No longer collected: {nodeid} (baseline line)",
            })
    report = {
        "schema_version": 1, "created_at": timestamp(),
        "run": after, "changes": changes, "findings": findings, "claims": [],
    }
    return report, paths
