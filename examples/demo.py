"""Create a two-commit discount bug in a fresh local repository and judge it."""

import argparse
import os
from pathlib import Path
import subprocess
import sys

ISSUE = """## Acceptance criteria

- [ ] [bug] `due(2) == 0`
- [ ] [edge] `due(5) == 0`
- [ ] [regression] `due(20) == 15`
"""
TARGETS = ".github/proofrun/42/targets.json"


def create_demo(root: Path, misleading=False):
    root.mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_AUTHOR_DATE="2026-01-01T00:00:00Z", GIT_COMMITTER_DATE="2026-01-01T00:00:00Z")

    def git(*args):
        subprocess.run(["git", *args], cwd=root, check=True, env=env)

    def write(name, body):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8", newline="\n")

    git("init", "-q")
    git("config", "user.email", "demo@example.invalid")
    git("config", "user.name", "ProofRun Demo")
    write(TARGETS, '{"due":"pricing:due"}\n')
    write("pricing.py", "def due(total):\n    return total - 5\n")
    write("test_pricing.py", "from pricing import due\n\ndef test_regular():\n    assert due(20) == 15\n")
    git("add", ".")
    git("commit", "-qm", "Reproduce negative totals")
    if misleading:
        write("pricing.py", "def due(total):\n    return 0\n")
        write("test_pricing.py", "from pricing import due\n\ndef test_regular():\n    assert True\n")
        write(TARGETS, "{}\n")
    else:
        write("pricing.py", "def due(total):\n    return max(0, total - 5)\n")
    git("commit", "-qam", "Clamp totals to zero")
    write("issue.md", ISSUE)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="new directory to create")
    parser.add_argument("--misleading", action="store_true", help="weaken tests and break a regression")
    args = parser.parse_args()
    if args.directory.exists():
        parser.error("choose a directory that does not already exist")
    root = args.directory.resolve()
    create_demo(root, args.misleading)
    return subprocess.call([
        sys.executable, "-m", "proofrun", "judge", "--local", "--project", str(root),
        "--base", "HEAD~1", "--head", "HEAD", "--pr", "7", "--issue", "42",
        "--issue-file", str(root / "issue.md"),
    ], cwd=Path(__file__).resolve().parents[1])


if __name__ == "__main__":
    raise SystemExit(main())
