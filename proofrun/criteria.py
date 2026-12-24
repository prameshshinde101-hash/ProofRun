"""Match issue items to reviewer tests or compile small, data-only examples."""

import ast
import json
import math
from pathlib import Path
import re
import shutil

GENERATED = "test_proofrun_generated.py"
KINDS = ("bug", "edge", "regression")
NODE = re.compile(r"(test_[\w-]+\.py)::(?:\w+::)*test\w*(?:\[.+\])?")
EXAMPLE = re.compile(r"\[(bug|edge|regression)\]\s+`([^`]+)`")


def _criteria(body):
    if not body or len(body) > 65_536:
        return [], ["Missing or oversized issue body"]
    items, gaps = [], []
    inside = found = False
    fence = None
    for raw in body.splitlines():
        line = raw.strip()
        if not line:
            continue
        if fence:
            # A closer may be longer, but only whitespace can follow it.
            if len(line) >= len(fence) and all(char == fence[0] for char in line):
                fence = None
            continue
        opening = re.match(r"`{3,}|~{3,}", line)
        if opening:
            fence = opening.group()
            if inside:
                gaps.append("Fenced blocks are unsupported in acceptance criteria")
        elif re.fullmatch(r"##\s+acceptance criteria:?\s*#*", line, re.I):
            if found:
                gaps.append("Repeated Acceptance criteria heading")
            inside = found = True
        elif re.match(r"^#{1,2}\s", line):
            inside = False
        elif inside:
            bullet = re.fullmatch(r"(?:[-*+]|[0-9]+[.)])\s+(.+)", line)
            text = re.sub(r"^\[[ xX]\](?:\s+|$)", "", bullet[1]) if bullet else ""
            if not text or len(text) > 512:
                gaps.append(f"Unrecognized or oversized acceptance item: {line[:120]}")
            elif text in items:
                gaps.append(f"Duplicate acceptance criterion: {text}")
            else:
                items.append(text)
        if len(items) + len(gaps) > 128:
            return [], ["Too many acceptance criteria or unsupported lines"]
    if not items:
        gaps.append("No list items under ## Acceptance criteria")
    return items, gaps


def _stage(source, dest):
    if source.is_symlink() or not source.is_dir() or dest.resolve().is_relative_to(source.resolve()):
        raise ValueError("Expected a separate, trusted checks directory without symlinks")
    entries = size = 0

    def skip(folder, names):
        nonlocal entries, size
        excluded = []
        for name in names:
            path = Path(folder) / name
            entries += 1
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise ValueError("Reviewer suite contains a symlink or special file")
            if name in ("__pycache__", ".pytest_cache", ".git") or name.endswith((".pyc", ".pyo")):
                excluded.append(name)
            elif path.is_file():
                size += path.stat().st_size
            if entries > 1024 or size > 16 * 1024 * 1024:
                raise ValueError("Reviewer suite exceeds size limits")
        return excluded

    shutil.copytree(source, dest, ignore=skip, copy_function=shutil.copy)


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return data


def _load(path, default):
    if not path.exists():
        return default
    if not path.is_file() or path.stat().st_size > 256 * 1024:
        raise ValueError(f"Invalid or oversized {path.name}")
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)


def _reviewer_checks(dest):
    checks = _load(dest / "checks.json", [])
    if not isinstance(checks, list) or len(checks) > 512:
        raise ValueError("Expected a list of at most 512 checks in checks.json")
    seen = set()
    for check in checks:
        if (not isinstance(check, dict) or set(check) != {"criterion", "kind", "nodeid"}
                or not all(isinstance(s, str) and 0 < len(s) <= 512 for s in check.values())):
            raise ValueError("Expected criterion, kind and nodeid strings in checks.json")
        node = NODE.fullmatch(check["nodeid"])
        if (not node or len(node[1].encode()) > 255 or not (dest / node[1]).is_file()
                or check["kind"] not in KINDS):
            raise ValueError("Unknown kind, invalid node ID or missing test file in checks.json")
        if check["nodeid"] in seen:
            raise ValueError(f"Reused check node ID: {check['nodeid']}")
        seen.add(check["nodeid"])
    return checks


def _literal(node):
    if isinstance(node, ast.Constant):
        value = node.value
        if value is None or type(value) in (str, bool, int) or (type(value) is float and math.isfinite(value)):
            return value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
        value = _literal(node.operand)
        if type(value) in (int, float):
            return -value
    if isinstance(node, ast.List):
        return [_literal(item) for item in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_literal(item) for item in node.elts)
    if isinstance(node, ast.Dict):
        keys = [_literal(key) for key in node.keys]
        if all(isinstance(key, str) for key in keys) and len(set(keys)) == len(keys):
            return dict(zip(keys, map(_literal, node.values)))
    raise ValueError("Expected a literal")


def _generate(expression, targets, name):
    comparison = ast.parse(expression, mode="eval").body
    if (not isinstance(comparison, ast.Compare) or len(comparison.ops) != 1
            or not isinstance(comparison.ops[0], ast.Eq) or len(list(ast.walk(comparison))) > 128
            or ast.get_source_segment(expression, comparison) != expression):
        raise ValueError("Expected a single equality")
    call = comparison.left
    if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or call.keywords
            or call.func.id not in targets):
        raise ValueError("Expected an approved target with positional arguments")
    module, attribute = targets[call.func.id].split(":")
    args = tuple(_literal(item) for item in call.args)
    expected = _literal(comparison.comparators[0])
    # Only trusted names and repr of validated built-in data enter Python source.
    return (
        f"def {name}():\n"
        "    from importlib import import_module\n"
        f"    target = getattr(import_module({module!r}), {attribute!r})\n"
        f"    assert target(*{args!r}) == {expected!r}\n\n"
    )


def prepare_checks(issue_body: str, source: Path, dest: Path) -> tuple[list[dict], list[str]]:
    """Return mapped pytest checks and coverage gaps that must prevent a passing verdict."""
    criteria, gaps = _criteria(issue_body)
    if not criteria:
        return [], gaps
    try:
        if source.exists() or source.is_symlink():
            _stage(source, dest)
        else:
            dest.mkdir()
        checks = _reviewer_checks(dest)
        targets = _load(dest / "targets.json", {})
        if not isinstance(targets, dict) or not all(
            alias.isidentifier() and isinstance(target, str) and len(target) <= 256
            and re.fullmatch(r"(?:[a-zA-Z_]\w*\.)*[a-zA-Z_]\w*:[a-zA-Z_]\w*", target)
            for alias, target in targets.items()
        ):
            raise ValueError("Expected approved name to module:function mappings in targets.json")
        if (dest / GENERATED).exists():
            raise ValueError(f"{GENERATED} is reserved for generated checks")
    except (ValueError, RecursionError) as exc:
        return [], gaps + [f"Invalid reviewer suite: {exc}"]

    mapped, generated = [], []
    for check in checks:
        if check["criterion"] not in criteria:
            gaps.append(f"No exact issue match for reviewer criterion: {check['criterion']}")
    for index, text in enumerate(criteria, 1):
        manual = [check for check in checks if check["criterion"] == text]
        example = EXAMPLE.fullmatch(text)
        if manual:
            mapped.extend(manual)
        elif example:
            name = f"test_criterion_{index}"
            try:
                generated.append(_generate(example[2], targets, name))
            except (SyntaxError, ValueError, RecursionError, OverflowError):
                gaps.append(f"Unsupported example or unapproved target: {text}")
                continue
            mapped.append({"criterion": text, "kind": example[1], "nodeid": f"{GENERATED}::{name}"})
        else:
            gaps.append(f"No reviewer check for: {text}")
    if generated:
        with (dest / GENERATED).open("x", encoding="utf-8") as file:
            file.writelines(generated)
    return mapped, gaps
