import hashlib
import json
import shlex
import subprocess

import pytest

from examples.demo import ISSUE, create_demo
from proofrun.cli import main


def run(root, *extra, linked=True):
    args = ["judge", "--project", str(root), "--pr", "7", "--base", "HEAD~1", "--head", "HEAD", "--local"]
    if linked:
        args.extend(["--issue", "42", "--issue-file", str(root / "issue.md")])
    code = main([*args, *extra])
    evidence = root / ".proofrun"
    data = json.loads((evidence / "report.json").read_text())
    card = (evidence / "card.md").read_text()
    assert card.startswith(f'<!-- proofrun:7:{data["pr"]["base"]}:{data["pr"]["head"]} -->')
    assert f"ProofRun · {data['status'].upper()}" in card
    return code, data


@pytest.mark.parametrize("misleading", [True, False])
def test_real_commits_and_replay(tmp_path, misleading, monkeypatch):
    root = tmp_path / "demo"
    create_demo(root, misleading)
    (root / "pricing.py").write_text("raise RuntimeError('uncommitted work')\n")
    code, data = run(root)
    assert data["issue_sha256"] == hashlib.sha256(ISSUE.encode()).hexdigest()
    assert data["runs"]["checks_base"]["tests"][0]["assertion_failure"]
    assert data["runs"]["head"]["counts"]["passed"] == 1
    assert data["runs"]["checks_head"]["tests"][0]["status"] == "passed"
    assert data["claims"][0]["verdict"] == "Verified"
    assert len(data["check_hashes"]) == 2
    if misleading:
        assert code == 1
        assert data["runs"]["regression"]["counts"]["failed"] == 1
        assert data["runs"]["checks_head"]["counts"]["failed"] == 1
        assert {f["kind"] for f in data["findings"]} >= {"assertion_weakened", "reviewer_suite_changed"}
    else:
        assert code == 0
        assert data["status"] == "pass"
        assert data["runs"]["checks_head"]["counts"]["passed"] == 3
        monkeypatch.chdir(root)
        assert main(shlex.split(data["replay"])[3:]) == 0
        replayed = json.loads((root / ".proofrun/replay/report.json").read_text())
        for key in ("check_hashes", "pr", "issue_sha256", "claims", "status"):
            assert replayed[key] == data[key]


def test_no_issue_or_partial_mapping_cannot_pass(tmp_path):
    root = tmp_path / "demo"
    create_demo(root)
    code, data = run(root, linked=False)
    assert code == 2 and data["pr"]["issue"] is None
    assert set(data["runs"]) == {"base", "head", "regression"}
    (root / "issue.md").write_text(ISSUE + "- [ ] Handle other currencies\n")
    code, data = run(root)
    assert code == 2
    assert "other currencies" in str(data["claims"])


def test_external_checks_ignore_project_discovery_hooks(tmp_path):
    root = tmp_path / "demo"
    create_demo(root)
    checks = tmp_path / "trusted"
    checks.mkdir()
    (root / "issue.md").write_text("## Acceptance criteria\n- Clamped\n- Exact\n")
    (checks / "checks.json").write_text(json.dumps([
        {"criterion": "Clamped", "kind": "bug", "nodeid": "test_due.py::test_clamp"},
        {"criterion": "Exact", "kind": "edge", "nodeid": "test_due.py::test_exact"},
    ]))
    (checks / "test_due.py").write_text(
        "from pricing import due\ndef test_clamp(): assert due(2) == 0\ndef test_exact(): assert due(5) == 0\n"
    )
    (root / "conftest.py").write_text("def pytest_collection_modifyitems(items): items.clear()\n")
    subprocess.run(["git", "add", "conftest.py"], cwd=root, check=True)
    subprocess.run(["git", "-c", "commit.gpgsign=false", "commit", "--amend", "-q", "--no-edit"],
                   cwd=root, check=True)
    code, data = run(root, "--checks", str(checks))
    assert code == 2
    assert data["run"]["counts"]["not_run"] == 1
    assert data["runs"]["checks_head"]["counts"]["passed"] == 2
    assert data["claims"][0]["verdict"] == "Verified"


def test_unchanged_bug_reproducer_and_errors_dont_prove_fix(tmp_path):
    root = tmp_path / "demo"
    create_demo(root)
    (root / "issue.md").write_text(ISSUE.replace("due(2) == 0", "due(20) == 15"))
    code, data = run(root)
    assert code == 2 and data["claims"][0]["verdict"] == "Unproven"
    (root / "issue.md").write_text(ISSUE.replace("due(2) == 0", "due(2) == 1"))
    code, data = run(root)
    assert code == 1 and data["claims"][0]["verdict"] == "False"


def test_edited_discovery_cannot_hide_a_new_test(tmp_path):
    root = tmp_path / "demo"
    create_demo(root)
    (root / "test_hidden.py").write_text("def test_hidden(): assert False\n")
    (root / "pytest.ini").write_text("[pytest]\naddopts = --ignore=test_hidden.py\n")
    subprocess.run(["git", "add", "pytest.ini", "test_hidden.py"], cwd=root, check=True)
    subprocess.run(["git", "-c", "commit.gpgsign=false", "commit", "--amend", "-q", "--no-edit"],
                   cwd=root, check=True)
    code, data = run(root)
    assert code == 2 and data["run"]["counts"]["passed"] == 1
    assert any(f["kind"] == "discovery_omission" and f["path"] == "test_hidden.py"
               for f in data["findings"])


def test_baseline_pins_non_python_expected_outputs(tmp_path):
    from proofrun.judge import _frozen_tree

    base, head, dest = [tmp_path / name for name in ("base", "head", "regression")]
    for root in (base, head):
        (root / "tests").mkdir(parents=True)
        (root / "tests/expected.json").write_text(root.name)
        (root / "app.py").write_text(root.name)
    files = {"tests/expected.json": "", "app.py": ""}
    _frozen_tree(base, head, dest, files, files, set())
    assert (dest / "tests/expected.json").read_text() == "base"
    assert (dest / "app.py").read_text() == "head"
