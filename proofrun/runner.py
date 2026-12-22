"""Run the observer as a separate process and interpret pytest phase reports."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import uuid

PROBE = Path(__file__).with_name("probe.py").resolve()
OUTCOMES = ("passed", "failed", "skipped", "xfailed", "xpassed", "errors", "deselected", "not_run")
DEFAULT_IMAGE = "proofrun-pytest:local"


def _outcome(phases):
    for phase in ("setup", "teardown"):
        if phases.get(phase, {}).get("outcome") == "failed":
            return "errors", phases[phase].get("detail", "")
    for phase in phases.values():
        if phase["outcome"] == "skipped":
            return ("xfailed" if "xfail" in phase else "skipped"), phase.get("detail", "")
    call = phases.get("call", {})
    if call.get("outcome") == "failed":
        return "failed", call.get("detail", "")
    if all(phases.get(p, {}).get("outcome") == "passed" for p in ("setup", "call", "teardown")):
        return ("xpassed" if "xfail" in call else "passed"), call.get("xfail", "")
    return "not_run", ""


def _interpret(raw, collect, log):
    counts = dict.fromkeys(OUTCOMES, 0)
    tests = []
    deselected = set(raw["deselected"])
    assertions = set(raw["assertions"])
    phases = raw["phases"]
    items = raw["items"]
    for nodeid, location in items.items():
        if nodeid in deselected:
            status, detail = "deselected", ""
        elif collect:
            status, detail = "collected", ""
        else:
            status, detail = _outcome(phases.get(nodeid, {}))
        if status in counts:
            counts[status] += 1
        test = dict(location, nodeid=nodeid, status=status)
        if status == "failed" and nodeid in assertions:
            test["assertion_failure"] = True
        if detail:
            test["detail"] = detail
        tests.append(test)

    issues = raw["collection_issues"]
    consistent = (
        not raw["duplicates"]
        and (phases.keys() | deselected) <= items.keys()
        and all(t["path"] for t in tests)
        and not (phases.keys() & deselected)
    )
    collected = raw["collected"] and consistent and not any(i["outcome"] == "failed" for i in issues)
    complete = (
        collected and raw["finished"] and not counts["not_run"]
        and raw["exit_code"] in (0, 1, 5)
    )
    result = {
        "exit_code": raw["exit_code"], "complete": complete, "collection_complete": collected,
        "counts": counts, "tests": tests, "collection_issues": issues,
        "pytest_version": raw["pytest_version"], "python_version": raw["python_version"],
        "args": raw["args"], "output_tail": log,
    }
    if not complete:
        result["error"] = (
            "Duplicate or inconsistent pytest reports" if not consistent
            else f"Pytest did not finish the full suite (exit {raw['exit_code']})"
        )
    return result


def _tail(stream):
    stream.seek(max(stream.tell() - 4000, 0))
    return stream.read().decode("utf-8", errors="replace").strip()


def _stop(process, container):
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        process.kill()
    process.wait()
    if container:
        try:
            subprocess.run(["docker", "rm", "-f", container], timeout=10,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            pass


@dataclass(frozen=True)
class Runner:
    local: bool = False
    image: str = DEFAULT_IMAGE
    timeout: int = 120

    def command(self, source, collect, target, name, checks=None):
        mode = "collect" if collect else "run"
        if self.local:
            return [sys.executable, "-I", "-B", str(PROBE), str(source), mode, target,
                    str(checks.resolve()) if checks else ""]
        uid = getattr(os, "getuid", lambda: 65534)() or 65534
        gid = getattr(os, "getgid", lambda: 65534)() or 65534
        mounts = ["--mount", f"type=bind,src={checks.resolve()},dst=/checks,readonly"] if checks else []
        return [
            "docker", "run", "--rm", "--pull=never", "--name", name,
            "--network=none", "--read-only", "--cap-drop=ALL",
            "--security-opt=no-new-privileges", "--pids-limit=128",
            "--memory=1g", "--cpus=2", "--user", f"{uid}:{gid}",
            "--tmpfs", "/tmp:rw,nosuid,nodev,size=512m", "--env", "HOME=/tmp",
            "--mount", f"type=bind,src={source},dst=/input,readonly",
            "--mount", f"type=bind,src={PROBE},dst=/probe.py,readonly",
            *mounts, "--entrypoint", "python", self.image, "-I", "-B", "/probe.py", "/input",
            mode, target, "/checks" if checks else "",
        ]

    def run(self, source: Path, *, collect=False, target="", checks: Path | None = None) -> dict:
        name = None if self.local else f"proofrun-{uuid.uuid4().hex}"
        command = self.command(source.resolve(), collect, target, name, checks)
        env = os.environ.copy()
        for key in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTEST_CURRENT_TEST", "PYTHONPATH"):
            env.pop(key, None)
        try:
            with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as log:
                process = subprocess.Popen(
                    command, stdout=output, stderr=log, stdin=subprocess.DEVNULL,
                    env=env, start_new_session=os.name == "posix",
                )
                try:
                    code = process.wait(timeout=self.timeout)
                except (subprocess.TimeoutExpired, KeyboardInterrupt):
                    _stop(process, name)
                    raise
                tail = _tail(log)
                if code:
                    raise ValueError(f"Runner exited {code}. {tail}")
                if output.tell() > 32 * 1024 * 1024:
                    raise ValueError("Observer report exceeds 32 MiB")
                output.seek(0)
                result = _interpret(json.load(output), collect, tail)
        except subprocess.TimeoutExpired:
            result = self._failed(f"Runner timed out after {self.timeout}s")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            result = self._failed(str(exc))
        result["runner"] = "local" if self.local else "docker"
        if not self.local:
            result["image"] = self.image
        return result

    @staticmethod
    def _failed(error):
        return {
            "exit_code": None, "complete": False, "collection_complete": False,
            "counts": dict.fromkeys(OUTCOMES, 0), "tests": [], "collection_issues": [],
            "error": error,
        }
