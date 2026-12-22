"""Compare an agent's selected claims with a saved local baseline."""

from pathlib import Path
import shutil
import tempfile

from .snapshot import load_baseline, snapshot_files, write_json
from .verdicts import UNKNOWN, all_pass, claim, compare, index, reproduced, status, test_changes


def check(root, state, runner, args):
    baseline = load_baseline(state)
    before = baseline["collection"]
    original = state / "baseline" / "tree"
    with tempfile.TemporaryDirectory(dir=state) as temp:
        current = Path(temp) / "current"
        files = snapshot_files(root, current)
        after = runner.run(current)
        report, paths = compare(original, current, baseline["files"], files, before, after)
        report["baseline"] = {"created_at": baseline["created_at"], "collection": before}
        claims = report["claims"]
        if args.all_pass or args.count is not None:
            claims.append(all_pass(before, after, args.count))
        if args.no_test_changes:
            claims.append(test_changes(report["changes"], paths, after))
        if args.reproducer:
            node = args.reproducer
            test = index(after).get(node)
            if not test or test["path"] not in files:
                claims.append(claim("Bug fixed", UNKNOWN, f"Reproducer not collected: {node}"))
            else:
                # Replay the final test file verbatim on baseline application code.
                replay = Path(temp) / "replay"
                shutil.copytree(original, replay)
                target = replay / test["path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(current / test["path"], target)
                old = runner.run(replay, target=node)
                report["reproduction"] = old
                claims.append(reproduced("Bug fixed for the supplied reproducer", old, after, node))
        elif args.bug_fixed:
            claims.append(claim("Bug fixed", UNKNOWN, "No reproducer specified. Supply --reproducer NODEID."))
        report["status"] = status(claims)
        write_json(state / "report.json", report)
        return report
