import json
from pathlib import Path

import pytest

from proofrun.criteria import GENERATED, prepare_checks
from proofrun.runner import Runner

HEADING = "## Acceptance criteria\n"
CHECK = {"criterion": "Refunds work.", "kind": "bug", "nodeid": "test_one.py::test_refund"}


@pytest.mark.parametrize("marker", ["~", "`"])
@pytest.mark.parametrize("width,suffix", [(3, ""), (4, "example"), (5, " extra")])
def test_invalid_closing_fences_do_not_expose_examples(tmp_path, source, marker, width, suffix):
    example = f"{marker * 4}md\n{marker * width}{suffix}\n{HEADING}- Example\n{marker * 5}  \n"
    body = example + HEADING + "- [bug] `due(2) == 0`"
    checks, gaps = prepare_checks(body, source, tmp_path / "suite")
    assert not gaps
    assert [check["criterion"] for check in checks] == ["[bug] `due(2) == 0`"]


@pytest.fixture
def source(tmp_path):
    directory = tmp_path / "reviewer"
    directory.mkdir()
    (directory / "targets.json").write_text('{"due":"pricing:due","echo":"pricing:echo"}')
    return directory


def manual(source, *checks):
    (source / "checks.json").write_text(json.dumps(checks))
    (source / "test_one.py").write_text("def test_refund(): pass")


def test_historical_more_itertools_example(tmp_path):
    fixture = Path(__file__).resolve().parents[1] / "benchmarks/real/more-itertools-462"
    source = fixture / "checks"
    checks, gaps = prepare_checks((fixture / "issue.md").read_text(), source, tmp_path / "suite")
    assert not gaps
    assert checks == json.loads((source / "checks.json").read_text())
    assert [check["kind"] for check in checks] == ["bug", "edge", "regression"]


def test_generated_checks_run_against_two_versions(tmp_path, source):
    marker = tmp_path / "should-not-exist"
    data = [f"');open('{marker}', 'w');#", -1, {"nested": [None, True]}]
    body = HEADING + (
        "- [ ] [bug] `due(2) == 0`\n"
        "* [X] [edge] `due(0) == 0`\n"
        f"1. [regression] `echo({data!r}) == {data!r}`\n"
        "## Notes\n- Not a criterion"
    )
    suite = tmp_path / "suite"
    checks, gaps = prepare_checks(body, source, suite)
    assert not gaps
    assert len(checks) == 3
    assert not (source / GENERATED).exists()
    project = tmp_path / "project"
    project.mkdir()
    code = "def echo(x): return x\ndef due(x): return "
    module = project / "pricing.py"
    module.write_text(code + "x")
    before = Runner(local=True).run(project, checks=suite)
    assert [t["nodeid"] for t in before["tests"]] == [check["nodeid"] for check in checks]
    assert [t["status"] for t in before["tests"]] == ["failed", "passed", "passed"]
    assert before["tests"][0]["assertion_failure"]
    module.write_text(code + "0")
    after = Runner(local=True).run(project, checks=suite)
    assert after["complete"] and after["counts"]["passed"] == 3
    assert not marker.exists()


def test_manual_mapping_keeps_exact_text_and_multiple_checks(tmp_path, source):
    extra = dict(CHECK, kind="edge", nodeid="test_one.py::TestOrder::test_refund[zero]")
    manual(source, CHECK, extra)
    body = "- Not part of issue\n" + HEADING + "+ [x] Refunds work.\n"
    checks, gaps = prepare_checks(body, source, tmp_path / "suite")
    assert not gaps and checks == [CHECK, extra]


def test_mismatches_and_unrecognized_lines_are_gaps(tmp_path, source):
    manual(source, CHECK)
    body = HEADING + "- Refunds work!\nAlso check inventory.\n- Refunds work!\n"
    checks, gaps = prepare_checks(body, source, tmp_path / "suite")
    assert checks == []
    for text in ("Refunds work.", "Refunds work!", "Also check inventory.", "Duplicate"):
        assert any(text in gap for gap in gaps)


@pytest.mark.parametrize("expression", [
    "due(2) != 1", "due(2) == 1 == 1", "due(2) == 1 or True", "due(**{}) == 0",
    "due(x=1) == 1", "due(*[1]) == 1", "pricing.due(2) == 0", "unknown(2) == 0",
    "due(2) == 0; pass", "due(2) == 1 + 1", "due(2) == __import__('os')",
    "due(1e999) == 1", "due(2) == True # avoid comparison", "due(2) == f'{2}'",
    "due([x for x in range(100)]) == []", "due(" + "1" * 512 + ") == 1",
])
def test_unsupported_expressions_cannot_generate_code(expression, tmp_path, source):
    suite = tmp_path / "suite"
    checks, gaps = prepare_checks(HEADING + f"- [bug] `{expression}`", source, suite)
    assert not checks and gaps
    assert not (suite / GENERATED).exists()


def test_rejects_nested_call_without_running_it(tmp_path, source):
    marker = tmp_path / "side-effect"
    body = HEADING + f"- [bug] `due(open('{marker}', 'w')) == 0`"
    checks, gaps = prepare_checks(body, source, tmp_path / "suite")
    assert not marker.exists()
    assert not checks and gaps


@pytest.mark.parametrize("checks", [
    [CHECK, dict(CHECK, criterion="Another item")], [CHECK, CHECK],
    [dict(CHECK, nodeid="../test_one.py::test_refund")], [dict(CHECK, kind="unknown")],
    [dict(CHECK, nodeid="test_" + "a" * 256 + ".py::test_refund")],
    [dict(CHECK, nodeid="test_two.py::test_missing")], [dict(CHECK, nodeid=[])], [None],
])
def test_invalid_reviewer_checks(tmp_path, source, checks):
    manual(source, *checks)
    result, gaps = prepare_checks(HEADING + "- Refunds work.", source, tmp_path / "suite")
    assert not result and gaps


@pytest.mark.parametrize("targets", ['{"due":"pricing:due","due":"os:system"}', '{"due":"x:bad()"}', '[]', '{'])
def test_invalid_targets_are_gaps(tmp_path, source, targets):
    (source / "targets.json").write_text(targets)
    result, gaps = prepare_checks(HEADING + "- [bug] `due(1) == 0`", source, tmp_path / "suite")
    assert not result and gaps


def test_rejects_symlinks_and_omits_caches(tmp_path, source):
    manual(source, CHECK)
    (source / "__pycache__").mkdir()
    (source / "__pycache__" / "bad.pyc").touch()
    (source / "nested").mkdir()
    link = source / "nested" / "link"
    link.symlink_to(tmp_path)
    body = HEADING + "- Refunds work."
    result, gaps = prepare_checks(body, source, tmp_path / "invalid")
    assert not result and "symlink" in gaps[0]
    link.unlink()
    result, gaps = prepare_checks(body, source, tmp_path / "suite")
    assert result and not gaps
    assert not (tmp_path / "suite" / "__pycache__").exists()


@pytest.mark.parametrize("body", [
    "", HEADING, HEADING + "- Unmapped", "x" * 65_537, "```\n" + HEADING + "- Unmapped\n```"
])
def test_missing_coverage_cannot_pass(tmp_path, body):
    result, gaps = prepare_checks(body, tmp_path / "missing", tmp_path / "suite")
    assert not result and gaps
