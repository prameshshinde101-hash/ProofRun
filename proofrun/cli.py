"""Command-line entry point."""

import argparse
import json
from pathlib import Path
import sys

from .local import check
from .runner import DEFAULT_IMAGE, Runner
from .snapshot import prepare_state, save_baseline
from .verdicts import EXIT_CODES


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="proofrun", description="Check AI coding claims with pytest evidence.")
    commands = parser.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--project", type=Path, default=Path.cwd(), help="project root (default: current directory)")
    mode = common.add_mutually_exclusive_group()
    mode.add_argument("--local", action="store_true", help="run trusted code on this host in a temporary copy")
    mode.add_argument("--docker", action="store_true", help="use a network-disabled container (default)")
    common.add_argument("--image", default=DEFAULT_IMAGE, help="local Docker image (default: %(default)s)")
    common.add_argument("--timeout", type=positive, default=120, help="seconds per pytest invocation")
    common.add_argument("--json", action="store_true", help="print the complete JSON result")
    snap = commands.add_parser("snapshot", parents=[common], help="save files and collect baseline tests")
    snap.add_argument("--replace", action="store_true", help="replace an existing baseline for a new task")
    verify = commands.add_parser("check", parents=[common], help="check selected claims against a snapshot")
    verify.add_argument("--all-pass", action="store_true", help="all tests ran and passed")
    verify.add_argument("--count", type=positive, help="expected number of passing tests, implies --all-pass")
    verify.add_argument("--no-test-changes", action="store_true", help="no tests were edited")
    verify.add_argument("--bug-fixed", action="store_true", help="record a bug-fix claim")
    verify.add_argument("--reproducer", metavar="NODEID", help="replay this test on old code, implies --bug-fixed")
    judge = commands.add_parser("judge", parents=[common], help="judge two Git commits with independent checks")
    judge.add_argument("--base", required=True, help="trusted base revision")
    judge.add_argument("--head", required=True, help="proposed revision")
    judge.add_argument("--pr", required=True, type=positive, help="pull request number")
    judge.add_argument("--issue", type=positive, help="linked issue number")
    judge.add_argument("--issue-file", type=Path, help="Markdown body of the linked issue")
    judge.add_argument("--checks", type=Path, help="override with a trusted external reviewer suite")
    judge.add_argument("--output", type=Path, help="evidence directory (default: PROJECT/.proofrun)")
    args = parser.parse_args(argv)
    if args.command == "check" and not any((args.all_pass, args.count, args.no_test_changes,
                                             args.bug_fixed, args.reproducer)):
        verify.error("select --all-pass, --count, --no-test-changes, --bug-fixed or --reproducer")
    if args.command == "judge" and bool(args.issue_file) != bool(args.issue):
        judge.error("provide --issue and --issue-file together")
    if args.image.startswith("-") or not args.image:
        parser.error("invalid image name")
    return args


def display(report, output):
    print(f"ProofRun · {report['status'].upper()}")
    for item in report["claims"]:
        print(f"  {item['verdict']:<10} {item['claim']}")
        for note in item["evidence"]:
            print(f"             {note}")
    findings = report["findings"]
    if findings:
        print(f"\nReview ({len(findings)})")
        for finding in findings[:12]:
            print(f"  {finding['path']}:{finding['line']}  {finding['message']}")
    print(f"\nReport  {output / 'report.json'}")
    if "pr" in report:
        print(f"Card    {output / 'card.md'}")


def main(argv=None):
    args = parse_args(argv)
    try:
        root = args.project.resolve(strict=True)
        if not root.is_dir():
            raise ValueError(f"Not a project directory: {root}")
        output = getattr(args, "output", None) or root / ".proofrun"
        prepare_state(output)
        runner = Runner(local=args.local, image=args.image, timeout=args.timeout)
        if args.command == "snapshot":
            data = save_baseline(root, output, runner, args.replace)
            if args.json:
                print(json.dumps(data))
            else:
                print(f"Saved {len(data['files'])} files and collected {len(data['collection']['tests'])} tests")
                print(f"Baseline  {output / 'baseline'}")
            return 0
        if args.command == "judge":
            from .judge import judge
            report = judge(root, output, runner, args)
        else:
            report = check(root, output, runner, args)
        if args.json:
            print(json.dumps(report))
        else:
            display(report, output)
        return EXIT_CODES[report["status"]]
    except (ValueError, OSError) as exc:
        print(f"proofrun: {exc}", file=sys.stderr)
        if not args.local and "docker" in str(exc).lower():
            print("Build the runner with docker build -t proofrun-pytest:local .", file=sys.stderr)
        return 3
