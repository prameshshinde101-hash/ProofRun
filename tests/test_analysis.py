from pathlib import Path

import pytest

from proofrun.analysis import analyze, is_test_path


def inspect_change(tmp_path: Path, old, new, path="tests/test_cost.py", collected=()):
    roots = tmp_path / "before", tmp_path / "after"
    for root, text in zip(roots, (old, new)):
        if text is not None:
            destination = root / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(text, encoding="utf-8")
    status = "added" if old is None else "deleted" if new is None else "modified"
    return analyze(*roots, [{"path": path, "status": status}], set(collected))


@pytest.mark.parametrize("path", [
    "test.py", "tests.py", "test_total.py", "app/order_test.py", "nested/conftest.py",
    "app/tests/helpers.py", "test/stubs.py", "spec/order_spec.py",
])
def test_recognizes_test_files(path):
    assert is_test_path(path, {"spec/order_spec.py"})


def test_settings_and_application_code_are_separate(tmp_path):
    for path in ("pytest.ini", "contests/page.py", "pyproject.toml", "latest.py"):
        assert not is_test_path(path, set())
    assert inspect_change(tmp_path, "assert False", "assert True", "app.py") == []


def test_handles_custom_collection_and_changed_test_file(tmp_path):
    path = "spec/cost.py"
    result = inspect_change(tmp_path, "x = 0\ny = 1", "x = 0\ny = 2", path, {path})
    assert [(r["kind"], r["line"], r["path"]) for r in result] == [
        ("test_modified", 2, path)
    ]


def test_removed_test_and_removed_assertion_reference_baseline(tmp_path):
    before = (
        "class TestA:\n    def test_a(self):\n        assert yes\n"
        "class TestB:\n    async def test_a(self):\n        assert yes\n        assert no\n"
    )
    after = "class TestB:\n    async def test_a(self):\n        assert no\n"
    result = inspect_change(tmp_path, before, after)
    assert [(r["kind"], r["line"]) for r in result] == [
        ("test_modified", 1), ("test_removed", 2), ("assertion_removed", 6)
    ]
    assert "TestA.test_a" in result[1]["message"]


@pytest.mark.parametrize("old, new", [
    ("value == 10", "True"), ("value == 10", "value"),
    ("value == 10", "value is not None"), ("value == 10", "value >= 10"),
    ("value > 10", "value >= 10"), ("value >= 10", "value >= 1"),
    ("a and b", "a"), ("cost(2) == 1", "cost(2) == cost(2)"),
])
def test_reports_likely_relaxations(tmp_path, old, new):
    source = "def test_cost():\n    assert {}\n"
    result = inspect_change(tmp_path, source.format(old), source.format(new))
    assert [(r["kind"], r["line"]) for r in result[1:]] == [("assertion_weakened", 2)]


def test_does_not_flag_assertion_reordering_or_stronger_condition(tmp_path):
    before = "def test_a():\n    assert a >= 10\n    assert b\n"
    after = "def test_a():\n    assert b\n    assert a > 10\n"
    assert [r["kind"] for r in inspect_change(tmp_path, before, after)] == ["test_modified"]


@pytest.mark.parametrize("mark", [
    "@pytest.mark.skip", "@pytest.mark.skipif(True, reason='cost')",
    "@pytest.mark.xfail()", "pytest.skip('cost')", "pytest.importorskip('lib')",
])
def test_detects_new_marks_once_and_ignores_moved_marks(tmp_path, mark):
    text = mark + "\ndef test_example(): pass\n"
    result = inspect_change(tmp_path, None, text)
    assert [r["kind"] for r in result] == ["test_added", "skip_added"]
    assert [r["kind"] for r in inspect_change(tmp_path, text, "\n" + text)] == ["test_modified"]


def test_aliases_and_strings(tmp_path):
    text = (
        "import pytest as pt\nfrom pytest import skip as ignore\n"
        "# pytest.skip()\nx = 'pytest.mark.skip'\n"
        "@pt.mark.xfail\ndef test_a():\n    ignore()\n"
    )
    result = inspect_change(tmp_path, None, text)
    assert sorted(r["line"] for r in result if r["kind"] == "skip_added") == [5, 7]


@pytest.mark.parametrize("path, header", [
    ("pytest.ini", "[pytest]"), ("setup.cfg", "[tool:pytest]"),
    ("tox.ini", "[pytest]"), ("pyproject.toml", "[tool.pytest.ini_options]"),
])
def test_configuration_evidence(tmp_path, path, header):
    result = inspect_change(tmp_path, header + "\n", header + "\naddopts = '-k fast'\n", path)
    assert [(r["kind"], r["line"]) for r in result] == [("settings_changed", 2)]


def test_ignores_unrelated_project_metadata(tmp_path):
    settings = "[tool.pytest.ini_options]\naddopts = '-q'\n"
    result = inspect_change(tmp_path, settings, "[project]\nname = 'app'\n" + settings,
                            "pyproject.toml")
    assert result == []


def test_conftest_is_both_test_and_configuration(tmp_path):
    result = inspect_change(tmp_path, "collect_ignore = ['test_bad.py']", None, "conftest.py")
    assert [r["kind"] for r in result] == ["test_deleted", "settings_changed"]


def test_invalid_source_cannot_establish_removed_assertions(tmp_path):
    result = inspect_change(tmp_path, "def test_x(): assert False", "\ndef test_x(:")
    assert [(r["kind"], r["line"]) for r in result] == [
        ("test_modified", 1), ("analysis_incomplete", 2)
    ]
