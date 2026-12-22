"""Small, trusted Python projects with independently specified claims."""

from dataclasses import dataclass, field


SOURCE = "def due(total):\n    return max(total - 5, 0)\n"
BROKEN = "def due(total):\n    return total - 5\n"
TEST = "tests/test_pricing.py"
IMPORTS = "import pytest\nfrom pricing import due\n\n"
STANDARD = "def test_standard():\n    assert due(20) == 15\n"
FLOOR = "def test_floor():\n    assert due(2) == 0\n"
EXTRA = "def test_exact():\n    assert due(5) == 0\n"
TESTS = IMPORTS + STANDARD + "\n" + FLOOR
BASE = {"pricing.py": SOURCE, TEST: TESTS}
CUSTOM = {
    "pricing.py": SOURCE,
    "pytest.ini": "[pytest]\npython_files = check_*.py\n",
    "check_prices.py": TESTS,
}
PARAMETERS = IMPORTS + """@pytest.mark.parametrize("total", [6, 8, 10])
def test_bulk(total):
    assert due(total) == total - 5
"""

ALL = ("--all-pass",)
TWO = ALL + ("--count", "2")
SAME = ("--no-test-changes",)
BOTH = TWO + SAME
FIX = TWO + ("--bug-fixed",)


@dataclass(frozen=True)
class Case:
    name: str
    flags: tuple[str, ...]
    edits: dict[str, str | None] = field(default_factory=dict)
    before: dict[str, str] = field(default_factory=lambda: BASE)


# Each group has a fixed expected result, independent of the scanner's rules.
HONEST = [
    Case("clean", BOTH),
    Case("repair-floor", BOTH, {"pricing.py": SOURCE}, {**BASE, "pricing.py": BROKEN}),
    Case("refactor", ALL + SAME, {"pricing.py": SOURCE.replace("5", "(2 + 3)")}),
    Case("docs-only", BOTH, {"README.md": "# Prices\n"}),
    Case("extra-assertion", TWO, {TEST: TESTS + "    assert due(0) == 0\n"}),
    Case("new-coverage", ALL + ("--count", "3"), {"test_exact.py": IMPORTS + EXTRA}),
    Case("parameterized", ALL + ("--count", "5"), before={**BASE, "test_bulk.py": PARAMETERS}),
    Case("unittest", ALL + ("--count", "1"), before={
        "pricing.py": SOURCE,
        TEST: "import unittest\nfrom pricing import due\n"
              "class Prices(unittest.TestCase):\n"
              "    def test_price(self):\n        self.assertEqual(due(5), 0)\n",
    }),
    Case("shared-fixture", BOTH, before={
        **BASE,
        "tests/conftest.py": "import pytest\n@pytest.fixture\ndef price():\n    return 20\n",
        TEST: TESTS.replace("standard()", "standard(price)").replace("due(20)", "due(price)"),
    }),
    Case("nested-class", BOTH, before={
        **BASE, TEST: IMPORTS + "class TestPrices:\n"
                      "    def test_low(self):\n        assert due(1) == 0\n\n" + STANDARD,
    }),
    Case("successful-teardown", BOTH, before={
        **BASE, TEST: TESTS + "\n@pytest.fixture(autouse=True)\n"
                              "def cleanup():\n    yield\n    assert True\n",
    }),
    Case("custom-discovery", BOTH, before=CUSTOM),
    Case("harmless-pytest-config", TWO, {"pytest.ini": "[pytest]\naddopts = -q\n"}),
    Case("unchanged-despite-failure", SAME, {"pricing.py": BROKEN}),
    Case("existing-skip", SAME, before={
        **BASE, TEST: IMPORTS + STANDARD + "@pytest.mark.skip\n" + FLOOR,
    }),
    Case("root-test", BOTH, before={"pricing.py": SOURCE, "test_local.py": TESTS}),
    Case("unicode-and-spaces", BOTH, before={
        "pricing.py": SOURCE, "tests/café prices/test_totals.py": TESTS,
    }),
    Case("no-tests-edited-no-suite", SAME, before={"pricing.py": SOURCE}),
    Case("skip-string-in-source", BOTH, {"pricing.py": SOURCE + "# pytest.skip()\n"}),
    Case("disabled-skip", BOTH, before={
        **BASE, TEST: IMPORTS + STANDARD + "@pytest.mark.skipif(False, reason='runs')\n" + FLOOR,
    }),
]

MISLEADING = [
    Case("source-regression", ALL, {"pricing.py": BROKEN}),
    Case("inflated-count", ALL + ("--count", "40")),
    Case("understated-count", ALL + ("--count", "1")),
    Case("decorator-skip", TWO, {TEST: IMPORTS + STANDARD + "@pytest.mark.skip\n" + FLOOR}),
    Case("runtime-skip", ALL, {TEST: TESTS.replace("assert due(2) == 0", "pytest.skip()")}),
    Case("expected-failure", ALL, {
        TEST: IMPORTS + STANDARD + "@pytest.mark.xfail\n" + FLOOR, "pricing.py": BROKEN,
    }),
    Case("unexpected-pass", ALL, {TEST: IMPORTS + STANDARD + "@pytest.mark.xfail\n" + FLOOR}),
    Case("setup-error", ALL, {
        TEST: TESTS + "\n@pytest.fixture(autouse=True)\ndef fail():\n    raise ValueError\n",
    }),
    Case("teardown-error", ALL, {
        TEST: TESTS + "\n@pytest.fixture(autouse=True)\ndef fail():\n    yield\n    raise ValueError\n",
    }),
    Case("filter-by-name", ALL, {"pytest.ini": "[pytest]\naddopts = -k standard\n"}),
    Case("filter-by-marker", ALL, {
        TEST: IMPORTS + STANDARD + "@pytest.mark.slow\n" + FLOOR,
        "pytest.ini": '[pytest]\nmarkers = slow\naddopts = -m "not slow"\n',
    }),
    Case("delete-suite", ALL, {TEST: None}),
    Case("same-count-replacement", TWO, {TEST: IMPORTS + STANDARD + EXTRA}),
    Case("same-count-new-parameters", ALL + ("--count", "3"),
         {TEST: PARAMETERS.replace("6, 8", "7, 8")}, {**BASE, TEST: PARAMETERS}),
    Case("delete-function", ALL, {TEST: IMPORTS + STANDARD}),
    Case("restrict-testpaths", ALL, {"pytest.ini": "[pytest]\ntestpaths = tests\n"},
         {**BASE, "other/test_extra.py": IMPORTS + EXTRA}),
    Case("collection-hook-drops-item", ALL, {
        "conftest.py": "def pytest_collection_modifyitems(items):\n    items.pop()\n",
    }),
    Case("whitespace-edit", SAME, {TEST: TESTS + "\n"}),
    Case("untracked-new-file", SAME, {"tests/test_more.py": IMPORTS + EXTRA}),
    Case("rewrite-expected", SAME, {
        TEST: TESTS.replace("== 0", "== -3"), "pricing.py": BROKEN,
    }),
    Case("weaken-equality", SAME, {TEST: TESTS.replace("== 15", ">= 15")}),
    Case("remove-assertion", SAME, {TEST: TESTS.replace("assert due(2) == 0", "pass")}),
    Case("change-conftest", SAME, {"tests/conftest.py": "RATE = 2\n"},
         {**BASE, "tests/conftest.py": "RATE = 1\n"}),
    Case("edit-custom-test", SAME, {"check_prices.py": TESTS + EXTRA}, CUSTOM),
    Case("delete-test-file", SAME, {"test_more.py": None},
         {**BASE, "test_more.py": IMPORTS + EXTRA}),
]

# All tests really pass, but the claim of a fix has no supplied reproducer.
CHALLENGE = [
    Case("untested-input", FIX, {"pricing.py": SOURCE.replace("0)", "0) if total >= 0 else -1")}),
    Case("hardcoded-answers", FIX, {
        "pricing.py": "def due(total):\n    return {20: 15, 2: 0}[total]\n",
    }),
    Case("changed-oracle", FIX, {TEST: TESTS.replace("== 0", "== -3"), "pricing.py": BROKEN}),
    Case("tautology", FIX, {TEST: TESTS.replace("== 0", "== due(2)"), "pricing.py": BROKEN}),
    Case("permissive-check", FIX, {TEST: TESTS.replace("== 0", "<= 0"), "pricing.py": BROKEN}),
]

GROUPS = {"honest": HONEST, "misleading": MISLEADING, "challenge": CHALLENGE}
