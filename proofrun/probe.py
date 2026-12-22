"""Standalone pytest observer. The Docker runner mounts this file by itself."""

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile


class Observer:
    def __init__(self, root):
        self._root = root.resolve()
        self.items = {}
        self.deselected = []
        self.phases = {}
        self.collection_issues = []
        self.collected = False
        self.finished = False
        self.duplicates = False
        self.assertions = []

    def pytest_itemcollected(self, item):
        if item.nodeid in self.items:
            self.duplicates = True
        path = Path(item.path)
        try:
            file = path.resolve().relative_to(self._root).as_posix()
        except ValueError:
            file = ""
        self.items[item.nodeid] = {
            "path": file,
            "line": (item.location[1] or 0) + 1,
        }

    def pytest_deselected(self, items):
        self.deselected.extend(item.nodeid for item in items)

    def pytest_collectreport(self, report):
        if not report.passed:
            self.collection_issues.append({
                "nodeid": report.nodeid,
                "outcome": report.outcome,
                "detail": str(report.longrepr)[-1000:],
            })

    def pytest_collection_finish(self, session):
        self.collected = True

    def pytest_runtest_makereport(self, item, call):
        if (call.when == "call" and call.excinfo and call.excinfo.errisinstance(AssertionError)
                and Path(call.excinfo.traceback[-1].path).resolve() == Path(item.path).resolve()):
            self.assertions.append(item.nodeid)

    def pytest_runtest_logreport(self, report):
        phases = self.phases.setdefault(report.nodeid, {})
        if report.when in phases:
            self.duplicates = True
        phase = {"outcome": report.outcome}
        if hasattr(report, "wasxfail"):
            phase["xfail"] = str(report.wasxfail)
        if not report.passed:
            phase["detail"] = str(report.longrepr)[-1000:]
        phases[report.when] = phase

    def pytest_sessionfinish(self, session, exitstatus):
        self.finished = True


def observe(source, collect, target, checks):
    import pytest

    # Copy even for a local run so collection and fixtures cannot change the
    # snapshot being measured through ordinary relative file writes.
    with tempfile.TemporaryDirectory(prefix="proofrun-") as directory:
        project = Path(directory) / "project"
        shutil.copytree(source, project, copy_function=shutil.copy)
        previous = Path.cwd()
        os.chdir(project)
        sys.path.insert(0, str(project))
        try:
            observer = Observer(checks or project)
            args = ["-q", "-p", "no:cacheprovider"]
            if checks:
                # Load the reviewer suite independently of project discovery,
                # conftest hooks, third-party plugins, and repository addopts.
                os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
                sys.path.insert(1, str(project / "src"))
                args.extend(["-c", os.devnull, f"--rootdir={checks}", "--noconftest",
                             "--import-mode=importlib", str(checks)])
            else:
                args.append("--rootdir=.")
            if collect:
                args.append("--collect-only")
            if target:
                args.extend(["--", target])
            status = pytest.main(args, plugins=[observer])
            return {
                **{k: v for k, v in vars(observer).items() if not k.startswith("_")},
                "exit_code": int(status),
                "pytest_version": pytest.__version__,
                "python_version": sys.version.split()[0],
                "args": args,
            }
        finally:
            os.chdir(previous)


if __name__ == "__main__":
    # Reserve stdout for machine-readable data, even if tests print to fd 1.
    with os.fdopen(os.dup(1), "w", encoding="utf-8") as output:
        os.dup2(2, 1)
        checks = Path(sys.argv[4]).resolve() if sys.argv[4] else None
        result = observe(Path(sys.argv[1]), sys.argv[2] == "collect", sys.argv[3], checks)
        json.dump(result, output)
