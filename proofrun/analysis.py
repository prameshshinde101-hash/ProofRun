"""Static evidence about changed tests. Heuristic findings warrant review."""

import ast
import re
from collections import defaultdict
from itertools import zip_longest
from pathlib import Path, PurePosixPath


def is_test_path(path: str, collected_paths: set[str]) -> bool:
    file = PurePosixPath(path)
    # Snapshots and expected-output fixtures can change the oracle as easily
    # as Python code. Include all files in conventional test directories.
    if path in collected_paths or {"tests", "test"}.intersection(file.parts[:-1]):
        return True
    return file.suffix == ".py" and (
        file.name in ("conftest.py", "test.py", "tests.py")
        or file.name.startswith("test_")
        or file.name.endswith("_test.py")
    )


_CONFIG_FILES = {"pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml", "conftest.py"}
_SECTIONS = {
    "setup.cfg": "tool:pytest",
    "tox.ini": "pytest",
    "pyproject.toml": "tool.pytest",
}


def _first_change(old, new):
    """Return the first changed line from numbered lines, ignoring shifted positions."""
    for left, right in zip_longest(old, new):
        if left is None or right is None or left[1] != right[1]:
            return (right or left)[0]
    return None


def _settings(lines, section):
    active = False
    for number, line in lines:
        header = re.match(rb"\s*\[([^\]]+)\]", line)
        if header:
            name = header[1].strip().decode("utf-8", "replace")
            active = name == section or name.startswith(section + ".")
        if active and line.strip() and not line.lstrip().startswith((b"#", b";")):
            yield number, line.strip()


_SKIPS = {
    "pytest.skip", "pytest.xfail", "pytest.importorskip",
    "unittest.skip", "unittest.skipIf", "unittest.skipUnless",
    "pytest.mark.skip", "pytest.mark.skipif", "pytest.mark.xfail",
}


def _imports(tree):
    names = {}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                names[alias.asname or alias.name] = alias.name
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return names


def _inspect(source):
    tree = ast.parse(source)
    imports = _imports(tree)
    tests = {}
    skips = defaultdict(list)
    assertions = defaultdict(list)

    def visit(node, scope):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = f"{scope}.{node.name}" if scope else node.name
            if not isinstance(node, ast.ClassDef) and node.name.startswith("test"):
                tests[scope] = node.lineno
        if isinstance(node, ast.Assert):
            assertions[scope].append(node)
        target = node.func if isinstance(node, ast.Call) else node
        if isinstance(target, (ast.Name, ast.Attribute)) and isinstance(target.ctx, ast.Load):
            root, dot, suffix = ast.unparse(target).partition(".")
            name = imports.get(root, root) + dot + suffix
            if name in _SKIPS:
                skips[scope, name, ast.dump(node)].append(node.lineno)
                return  # Count a call and its attribute just once.
        for child in ast.iter_child_nodes(node):
            visit(child, scope)

    visit(tree, "")
    return tests, skips, assertions


def _weaker(old, new):
    if isinstance(new, ast.Constant) and bool(new.value):
        return True
    if (isinstance(new, ast.Compare) and len(new.ops) == 1 and isinstance(new.ops[0], ast.Eq)
            and ast.dump(new.left) == ast.dump(new.comparators[0])):
        return True
    if isinstance(old, ast.BoolOp) and isinstance(old.op, ast.And):
        return any(ast.dump(part) == ast.dump(new) for part in old.values)
    if not isinstance(old, ast.Compare) or len(old.ops) != 1:
        return False
    if ast.dump(old.left) == ast.dump(new):
        return True
    if not isinstance(new, ast.Compare) or len(new.ops) != 1:
        return False
    if ast.dump(old.left) != ast.dump(new.left):
        return False

    before, after = old.comparators[0], new.comparators[0]
    op, replacement = type(old.ops[0]), type(new.ops[0])
    if replacement in (ast.IsNot, ast.NotEq) and isinstance(after, ast.Constant) and after.value is None:
        return op in (ast.Eq, ast.Is) and not (isinstance(before, ast.Constant) and before.value is None)
    if ast.dump(before) == ast.dump(after):
        return (op in (ast.Eq, ast.Gt) and replacement == ast.GtE
                or op in (ast.Eq, ast.Lt) and replacement == ast.LtE)
    if all(isinstance(n, ast.Constant) and type(n.value) in (int, float) for n in (before, after)):
        if after.value < before.value:
            return op in (ast.Eq, ast.Gt, ast.GtE) and replacement in (ast.Gt, ast.GtE)
        if after.value > before.value:
            return op in (ast.Eq, ast.Lt, ast.LtE) and replacement in (ast.Lt, ast.LtE)
    return False


def _check_source(old, new, report):
    try:
        old_tests, old_skips, old_asserts = _inspect(old)
        new_tests, new_skips, new_asserts = _inspect(new)
    except (SyntaxError, ValueError, RecursionError) as exc:
        report("analysis_incomplete", getattr(exc, "lineno", None) or 1,
               f"Could not analyze test source: {exc}")
        return

    for name, line in old_tests.items():
        if name not in new_tests:
            report("test_removed", line, f"Test {name} removed or renamed (baseline line)")
    for key, lines in new_skips.items():
        for line in lines[len(old_skips[key]):]:
            report("skip_added", line, f"Added or changed {key[1]}")

    for scope, previous in old_asserts.items():
        if scope in old_tests and scope not in new_tests:
            continue
        # Match unchanged assertions first so reordered checks don't look weaker.
        unmatched = defaultdict(list)
        for stmt in previous:
            unmatched[ast.dump(stmt.test)].append(stmt)
        added = []
        for stmt in new_asserts[scope]:
            matches = unmatched[ast.dump(stmt.test)]
            if matches:
                matches.pop()
            else:
                added.append(stmt)
        removed = [stmt for group in unmatched.values() for stmt in group]
        for stmt in added:
            for prior in removed:
                if _weaker(prior.test, stmt.test):
                    report("assertion_weakened", stmt.lineno,
                           f"Possibly weaker assertion in {scope or 'module'}")
                    removed.remove(prior)
                    break
        count = len(previous) - len(new_asserts[scope])
        if count > 0:
            noun = "assertion" if count == 1 else "assertions"
            report("assertion_removed", removed[0].lineno,
                   f"{scope or 'Module'} has {count} fewer {noun} (baseline line)")


def analyze(before: Path, after: Path, changes: list[dict], collected_paths: set[str]) -> list[dict]:
    """Return line-level evidence, with deleted items located in the baseline."""
    findings = []
    for change in changes:
        path, status = change["path"], change["status"]
        name = PurePosixPath(path).name
        is_test = is_test_path(path, collected_paths)
        if not is_test and name not in _CONFIG_FILES and name not in _SECTIONS:
            continue

        def report(kind, line, message):
            findings.append({"kind": kind, "path": path, "line": line, "message": message})

        if is_test and not path.endswith(".py") and name not in _CONFIG_FILES and name not in _SECTIONS:
            report(f"test_{status}", 1, f"Test data file {status}")
            continue
        if any(p.is_file() and p.stat().st_size > 2 * 1024 * 1024 for p in (before / path, after / path)):
            report("analysis_incomplete", 1, "File exceeds the 2 MiB source analysis limit")
            continue
        old = (before / path).read_bytes() if status != "added" else b""
        new = (after / path).read_bytes() if status != "deleted" else b""
        left = list(enumerate(old.splitlines(keepends=True), 1))
        right = list(enumerate(new.splitlines(keepends=True), 1))
        line = _first_change(left, right) or 1
        if is_test:
            report(f"test_{status}", line, f"Test file {status}")
            if path.endswith(".py") and status != "deleted":
                _check_source(old, new, report)
        if name in _CONFIG_FILES:
            report("settings_changed", line, f"Pytest configuration file {status}")
        elif name in _SECTIONS:
            section = _SECTIONS[name]
            line = _first_change(_settings(left, section), _settings(right, section))
            if line:
                report("settings_changed", line, "Pytest settings changed")
    return findings
