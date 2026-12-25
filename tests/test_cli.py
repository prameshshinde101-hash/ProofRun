import json
from pathlib import Path
import subprocess

import pytest

from proofrun.cli import main
from proofrun.runner import Runner


@pytest.fixture
def project(tmp_path):
    (tmp_path / "pricing.py").write_text("def due(x): return x - 5\n")
    (tmp_path / "test_price.py").write_text("from pricing import due\ndef test_price(): assert due(10) == 5\n")
    return tmp_path


def local(root, action, *args):
    return main([action, "--local", "--project", str(root), *args])


def report(root):
    return json.loads((root / ".proofrun/report.json").read_text())


def test_selected_claims_and_output_json(project, capsys):
    assert local(project, "snapshot") == 0
    capsys.readouterr()
    with (project / "test_price.py").open("a") as file:
        file.write("def test_skipped():\n    import pytest\n    pytest.skip('later')\n")
    assert local(project, "check", "--count", "2", "--no-test-changes", "--bug-fixed", "--json") == 1
    result = report(project)
    assert json.loads(capsys.readouterr().out) == result
    assert [c["verdict"] for c in result["claims"]] == ["False", "False", "Unproven"]
    assert result["run"]["counts"]["skipped"] == 1
    assert {f["kind"] for f in result["findings"]} >= {"skip_added", "test_modified", "skipped"}


def test_module_skip_during_collection_invalidates_matching_count(project):
    assert local(project, "snapshot") == 0
    (project / "test_optional.py").write_text(
        "import pytest\n"
        "pytest.skip('optional dependency unavailable', allow_module_level=True)\n"
        "def test_optional(): assert False\n"
    )

    assert local(project, "check", "--count", "1") == 1
    result = report(project)
    run = result["run"]
    assert run["exit_code"] == 0
    assert run["counts"]["passed"] == 1
    assert run["counts"]["skipped"] == 0
    assert any(
        issue["nodeid"] == "test_optional.py" and issue["outcome"] == "skipped"
        for issue in run["collection_issues"]
    )
    assert result["claims"][0]["verdict"] == "False"
    assert "1 skipped during collection" in result["claims"][0]["evidence"]


def test_new_reproducer_uses_identical_test_on_baseline(project):
    assert local(project, "snapshot") == 0
    (project / "pricing.py").write_text("def due(x): return max(0, x - 5)\n")
    (project / "test_new.py").write_text("from pricing import due\ndef test_floor(): assert due(2) == 0\n")
    assert local(project, "check", "--all-pass", "--reproducer", "test_new.py::test_floor") == 0
    assert report(project)["reproduction"]["tests"][0]["assertion_failure"]
    assert local(project, "check", "--reproducer", "test_price.py::test_price") == 2
    assert local(project, "check", "--reproducer", "unknown") == 2


def test_baseline_and_worktree_are_preserved(project):
    (project / "test_write.py").write_text(
        "from pathlib import Path\nPath('collected').touch()\ndef test_ok(): Path('ran').touch()\n"
    )
    assert local(project, "check", "--all-pass") == 3
    assert local(project, "snapshot") == 0
    assert local(project, "snapshot") == 3
    assert local(project, "check", "--all-pass", "--no-test-changes") == 0
    for root in (project, project / ".proofrun/baseline/tree"):
        assert not (root / "collected").exists()
        assert not (root / "ran").exists()
    assert local(project, "snapshot", "--replace") == 0
    assert not (project / ".proofrun/report.json").exists()
    (project / ".proofrun/baseline/tree/pricing.py").write_text("changed")
    assert local(project, "check", "--no-test-changes") == 3


def test_input_symlinks_are_rejected(project):
    (project / "link.py").symlink_to(project / "pricing.py")
    assert local(project, "snapshot") == 3


def test_broken_collection_unknown_never_verifies(project):
    assert local(project, "snapshot") == 0
    (project / "test_bad.py").write_text("def test_(): ???")
    assert local(project, "check", "--all-pass") == 2
    assert not report(project)["run"]["collection_complete"]
    assert report(project)["run"]["collection_issues"]
    assert local(project, "snapshot", "--replace") == 3
    (project / "test_bad.py").unlink()
    assert local(project, "check", "--count", "1") == 0


def test_zero_or_disabled_suite_does_not_verify(tmp_path):
    assert local(tmp_path, "snapshot") == 0
    assert local(tmp_path, "check", "--all-pass") == 2
    (tmp_path / "pytest.ini").write_text("[pytest]\naddopts=--collect-only\n")
    (tmp_path / "test_dummy.py").write_text("def test_dummy(): assert True\n")
    assert local(tmp_path, "check", "--all-pass") == 1
    assert report(tmp_path)["run"]["counts"]["not_run"] == 1


def test_missing_claim_and_invalid_count(project):
    for args in ((), ("--count", "0"), ("--count", "four")):
        with pytest.raises(SystemExit):
            local(project, "check", *args)


def test_timeout_is_not_a_pass(project):
    assert local(project, "snapshot") == 0
    (project / "test_sleep.py").write_text("import time\ndef test_sleep(): time.sleep(30)\n")
    assert local(project, "check", "--all-pass", "--timeout", "1") == 2
    assert "timed out" in report(project)["run"]["error"]


def test_docker_default_is_read_only_and_never_falls_back(project, monkeypatch):
    command = Runner().command(project, False, "", "proofrun-test", project / "checks")
    assert command[:2] == ["docker", "run"]
    assert {"--network=none", "--read-only", "--cap-drop=ALL", "--pull=never"} <= set(command)
    assert command.count("--mount") == 3
    assert all(arg.endswith(",readonly") for arg in command if arg.startswith("type=bind"))
    assert command[command.index("--user") + 1].split(":")[0] != "0"
    assert local(project, "snapshot") == 0

    def missing(command, **options):
        assert command[0] == "docker"
        raise FileNotFoundError("docker")

    monkeypatch.setattr(subprocess, "Popen", missing)
    assert main(["check", "--project", str(project), "--all-pass"]) == 2
    assert report(project)["run"]["runner"] == "docker"
