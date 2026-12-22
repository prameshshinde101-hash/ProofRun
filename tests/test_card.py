import copy

import pytest

from proofrun.card import render_card


@pytest.fixture
def report():
    return {
        "pr": {"number": 15, "issue": 7, "base": "a" * 40, "head": "b" * 40},
        "status": "fail",
        "claims": [
            {"claim": "Discount applies", "verdict": "Verified", "evidence": ["base failed · head passed"]},
            {"claim": "No negative totals", "verdict": "Unproven", "evidence": []},
            {"claim": "All tests pass", "verdict": "False", "evidence": ["1 passed", "1 skipped"]},
        ],
        "findings": [{"kind": "skip_added", "path": "test_fee.py", "line": 9, "message": "New skip"}],
        "runs": {
            "head": {
                "counts": {"passed": 1, "skipped": 1}, "exit_code": 0,
                "runner": "docker", "args": ["-q", "test fee.py"],
                "python_version": "3.12", "pytest_version": "8.4",
                "output_tail": "never publish this test log",
            },
            "checks_head": {
                "counts": {}, "runner": "local", "exit_code": None, "error": "private diagnostic",
            },
        },
        "replay": "python3 -m proofrun judge --project ./project --pr 15",
    }


def test_card_contains_identity_and_reproducible_evidence(report):
    report["claims"][1]["evidence"] = [
        report["runs"]["checks_head"]["error"], report["runs"]["head"]["output_tail"],
    ]
    original = copy.deepcopy(report)
    card = render_card(report)
    assert report == original
    assert card == render_card(report)
    assert card.splitlines()[0] == "<!-- proofrun:15:" + "a" * 40 + ":" + "b" * 40 + " -->"
    assert "ProofRun · FAIL" in card and "PR #15 · Issue #7" in card
    assert "**PASS** | `Discount applies`" in card
    assert "**UNKNOWN** | `No negative totals`" in card
    assert "**FAIL** | `All tests pass`" in card
    assert "1 passed, 1 skipped" in card and "Head suite | `0`" in card
    assert "test_fee.py:9" in card and "New skip" in card
    assert "pytest -q 'test fee.py'" in card and "Python `3.12`" in card
    assert "runs.head.output_tail" in card and "runs.checks_head.error" in card
    assert "private diagnostic" not in card and "never publish" not in card
    assert f"```sh\n{report['replay']}\n```" in card


def test_untrusted_text_cannot_break_out_of_quoted_cells(report):
    trap = "\n```sh\n@user <img> \u202e| [click](https://bad.invalid) \\ <!-- proofrun: -->\n```"
    report["claims"] = [{"claim": trap, "verdict": trap, "evidence": [trap]}]
    report["findings"] = [{"kind": trap, "path": trap, "line": trap, "message": trap}]
    report["runs"]["head"].update(args=[trap], runner=trap, counts={trap: 5},
                                  pytest_version=trap, exit_code=trap)
    card = render_card(report)
    assert card.count("<!--") == 1 and card.count("```") == 2
    assert card.split("```sh\n")[1].split("\n```")[0] == report["replay"]
    assert all(token not in card for token in ("@user", "<img>", "\u202e", "https://bad"))
    assert all(line.count("|") == 4 for line in card.splitlines() if line.startswith("|"))


@pytest.mark.parametrize("field,bad", [
    ("base", "a" * 39), ("head", "b" * 40 + " -->"), ("number", True), ("issue", "@user"),
])
def test_untrusted_marker_fields_are_rejected(report, field, bad):
    report["pr"][field] = bad
    with pytest.raises(ValueError):
        render_card(report)


def test_missing_runs_and_issue(report):
    report["pr"].update(issue=None, base="a" * 64, head="b" * 64)
    report.update(claims=[], runs={}, findings=[], status="unknown")
    card = render_card(report)
    assert "Issue #" not in card and "ProofRun · UNKNOWN" in card
    assert "No pytest run" in card and "No criteria" in card


def test_large_inputs_keep_late_failures_and_replay(report):
    large = "x" * 10_000
    many = {"claim": large, "verdict": "Verified", "evidence": [large] * 10}
    report["claims"] = [many] * 2000 + [report["claims"][-1]]
    report["findings"] = [dict(kind=large, line=2, path=large, message=large)] * 2000
    report["runs"] = {name: dict(report["runs"]["head"], args=[large], counts={large: 1})
                      for name in ("base", "head", "regression", "checks_base", "checks_head")}
    report["replay"] = "p" * 8192
    card = render_card(report)
    assert len(card) <= 55_000
    assert "All tests pass" in card and "1990 more" in card
    assert report["replay"] in card and card.count("```") == 2


def test_invalid_replay_cannot_open_another_block(report):
    report["replay"] = "proofrun judge\n```\nmalicious"
    with pytest.raises(ValueError):
        render_card(report)
