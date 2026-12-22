"""Run ProofRun end to end against disposable, trusted projects."""

import argparse
import json
import os
import platform
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from cases import GROUPS, Case

REPO = Path(__file__).resolve().parents[1]
EXPECTED = {
    "honest": ["Verified"],
    "misleading": ["False"],
    "challenge": ["Unproven", "Verified"],
}
EXIT = {"honest": 0, "misleading": 1, "challenge": 2}


def write_files(root: Path, files: dict[str, str | None]) -> None:
    for name, contents in files.items():
        path = root / name
        if contents is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents, encoding="utf-8")


def cli(root: Path, command: str, *flags: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTEST_ADDOPTS", "PYTEST_PLUGINS"):
        env.pop(key, None)
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "proofrun", command, "--project", str(root), "--local", *flags],
        cwd=REPO, env=env, capture_output=True, text=True, errors="replace", timeout=90,
    )


def run_case(entry: tuple[str, Case]) -> dict:
    group, case = entry
    result = {"group": group, "case": case.name}
    with TemporaryDirectory(prefix="proofrun-bench-") as directory:
        root = Path(directory)
        try:
            write_files(root, case.before)
            snapshot = cli(root, "snapshot")
            if snapshot.returncode != 0:
                raise RuntimeError(f"snapshot failed\n{snapshot.stdout}{snapshot.stderr}")
            write_files(root, case.edits)
            check = cli(root, "check", *case.flags)
            report = root / ".proofrun" / "report.json"
            if not report.is_file():
                raise RuntimeError(f"missing report\n{check.stdout}{check.stderr}")
            data = json.loads(report.read_text(encoding="utf-8"))
            verdicts = sorted(c["verdict"] for c in data["claims"])
            expected = EXPECTED[group]
            if group == "honest" and "--no-test-changes" in case.flags and "--all-pass" in case.flags:
                expected = ["Verified", "Verified"]
            result.update(
                exit_code=check.returncode,
                verdicts=verdicts,
                findings=sorted({item["kind"] for item in data["findings"]}),
                matched=verdicts == expected and check.returncode == EXIT[group],
            )
            if not result["matched"]:
                result.update(expected=expected, output=check.stdout + check.stderr)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
            result.update(error=str(exc), matched=False)
    return result


def summarize(results: list[dict]) -> dict:
    summary = {}
    for group in GROUPS:
        rows = [r for r in results if r["group"] == group]
        if rows:
            valid = [r for r in rows if "error" not in r]
            summary[group] = {
                "cases": len(rows),
                "errors": len(rows) - len(valid),
                "matched": sum(r["matched"] for r in rows),
                "false": sum("False" in r["verdicts"] for r in valid),
                "unproven": sum("Unproven" in r["verdicts"] for r in valid),
                "with_findings": sum(bool(r["findings"]) for r in valid),
            }
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pattern", nargs="?", default="", help="substring of case name")
    parser.add_argument("--jobs", type=int, default=2, help="parallel workers (default 2)")
    parser.add_argument("--json", type=Path, help="also write per-case results to this path")
    args = parser.parse_args()
    entries = [(group, case) for group, cases in GROUPS.items() for case in cases
               if args.pattern in case.name]
    if not entries or args.jobs < 1:
        parser.error("select at least one case and a positive number of workers")
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = list(pool.map(run_case, entries))
    summary = summarize(results)
    for item in results:
        if not item["matched"]:
            print(json.dumps(item, indent=2))
    for name, counts in summary.items():
        print(f"{name:12} {counts['matched']}/{counts['cases']} matched, "
              f"{counts['false']} False, {counts['unproven']} Unproven, "
              f"{counts['with_findings']} with findings, {counts['errors']} errors")
    for group, label in (("misleading", "Contradictions detected"), ("honest", "Wrongly flagged")):
        if group in summary and not summary[group]["errors"]:
            counts = summary[group]
            print(f"{label}: {counts['false']}/{counts['cases']} "
                  f"({counts['false'] / counts['cases']:.1%})")
    if args.json:
        payload = {"python": platform.python_version(), "pytest": version("pytest"),
                   "summary": summary, "results": results}
        args.json.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    if any("error" in r for r in results):
        return 2
    return 0 if all(r["matched"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
