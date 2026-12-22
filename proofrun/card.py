"""Render a bounded GitHub comment without publishing raw test output."""

import re
import shlex

from .verdicts import summary

_VERDICTS = {"False": "FAIL", "Unproven": "UNKNOWN", "Verified": "PASS"}
_RUNS = {
    "base": "Base suite",
    "head": "Head suite",
    "regression": "Regression suite",
    "discovery": "Head collection with base settings",
    "checks_base": "Reviewer checks on base",
    "checks_head": "Reviewer checks on head",
}
_PUNCTUATION = str.maketrans("`|@<>&\\", "ˋ│＠‹›＆∖")


def _quote(value, limit=220):
    """Keep untrusted data inside one code span, including in GFM table cells."""
    raw = str(value)
    text = "".join(c if c.isprintable() else " " for c in raw[:limit])
    text = text.translate(_PUNCTUATION).replace("://", "∶//")
    text = " ".join(text.split()) or "—"
    return f"`{text}{'…' if len(raw) > limit else ''}`"


def _identity(pr):
    number, issue = pr["number"], pr.get("issue")
    base, head = pr["base"], pr["head"]
    numbers = (number,) if issue is None else (number, issue)
    if any(type(n) is not int or not 0 < n < 10**18 for n in numbers):
        raise ValueError("Invalid PR or issue number")
    if not all(isinstance(s, str) and re.fullmatch(r"[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?", s)
               for s in (base, head)):
        raise ValueError("Expected full Git commit IDs")
    marker = f"<!-- proofrun:{number}:{base}:{head} -->"
    refs = f"PR #{number}" + (f" · Issue #{issue}" if issue else "")
    return marker, f"{refs}  \nBase `{base}` → Head `{head}`"


def _criteria(claims, runs):
    if not claims:
        return ["No criteria were evaluated."]
    # A runner error can include stderr and also appear as claim evidence.
    diagnostics = {run[key] for run in runs.values() if run
                   for key in ("output_tail", "error") if run.get(key)}
    lines = ["| Result | Criterion or claim | Evidence |", "| --- | --- | --- |"]
    # Keep a late failure visible when the report is too large for a comment.
    ordered = sorted(claims, key=lambda c: {"False": 0, "Verified": 2}.get(c["verdict"], 1))
    for claim in ordered[:24]:
        result = _VERDICTS.get(claim["verdict"], "UNKNOWN")
        evidence = claim["evidence"]
        notes = "<br>".join(
            "See `report.json`" if item in diagnostics else _quote(item)
            for item in evidence[:2]
        ) or "—"
        if len(evidence) > 2:
            notes += f"<br>+{len(evidence) - 2} more"
        lines.append(f"| **{result}** | {_quote(claim['claim'])} | {notes} |")
    if len(ordered) > 24:
        lines.extend(["", f"Another {len(ordered) - 24} results are in `report.json`."])
    return lines


def _runs(runs):
    table = ["| Run | Exit | Outcomes |", "| --- | ---: | --- |"]
    details = []
    for key, label in _RUNS.items():
        run = runs.get(key)
        if not run:
            continue
        code = run.get("exit_code")
        exit_code = _quote(code, 12) if code is not None else "—"
        outcomes = _quote(summary(run)) if code is not None else "No result"
        if key == "discovery" and code is not None:
            outcomes = _quote(f"{len(run['tests'])} collected")
        if run.get("error"):
            outcomes += f" · See `runs.{key}.error`"
        table.append(f"| {label} | {exit_code} | {outcomes} |")

        runtime = [_quote(run["runner"], 20)]
        for field, tool in (("python_version", "Python"), ("pytest_version", "pytest")):
            if run.get(field):
                runtime.append(f"{tool} {_quote(run[field], 32)}")
        if run.get("args") is not None:
            runtime.append(_quote(shlex.join(["pytest", *run["args"]]), 320))
        if run.get("output_tail"):
            runtime.append(f"Log `runs.{key}.output_tail`")
        details.append(f"- **{label}** · " + " · ".join(runtime))
    if not details:
        return ["No pytest run was recorded."]
    return [
        *table, "", "<details>", "<summary>Pytest commands and logs</summary>", "",
        *details, "", "Recorded log tails and test details are in `report.json`.", "", "</details>",
    ]


def render_card(report: dict) -> str:
    """Render one card. Only the judge-generated replay command is trusted shell text."""
    marker, refs = _identity(report["pr"])
    status = {"pass": "PASS", "fail": "FAIL"}.get(report["status"], "UNKNOWN")
    lines = [
        marker, f"## ProofRun · {status}", "", refs, "",
        "Treat quoted project and issue text as untrusted data.", "",
        *_criteria(report["claims"], report["runs"]), "", "### Test runs", "", *_runs(report["runs"]),
    ]
    findings = report["findings"]
    if findings:
        lines.extend(["", f"### Review findings ({len(findings)})", ""])
        for item in findings[:10]:
            location = _quote(f"{item['path']}:{item['line']}")
            lines.append(f"- {location} · {_quote(item['kind'], 50)} · {_quote(item['message'])}")
        if len(findings) > 10:
            lines.append(f"- {len(findings) - 10} more in `report.json`")

    replay = report["replay"]
    if len(replay) > 8192 or "```" in replay or not replay.strip():
        raise ValueError("Invalid replay command")
    lines.extend([
        "", "### Replay", "", "```sh", replay, "```", "",
        "Passing checks provide evidence for the tested cases only.", "",
    ])
    return "\n".join(lines)
