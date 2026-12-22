"""Read a PR as data. Never check out, import or execute the submitted tree."""

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.request import Request, urlopen


def linked_issue(body):
    """Only a single, explicit same-repository closing reference is supported."""
    text = re.sub(r"<!--.*?-->|```.*?```|~~~.*?~~~|`[^`]*`", "", body or "", flags=re.S)
    text = re.sub(r"^\s*>.*$", "", text, flags=re.M)
    keyword = r"\b(?:fixes|closes|resolves)\s*:?\s*"
    matches = re.findall(keyword + r"#([1-9][0-9]{0,9})\b", text, flags=re.I)
    if len(set(matches)) != 1 or re.search(keyword + r"#\d+\s*(?:,|and|&)\s*#", text, re.I):
        return None
    return int(matches[0])


def fetch_head(number, base, head, token):
    if type(number) is not int or number < 1:
        raise ValueError("Invalid pull request number")
    if any(not re.fullmatch("[0-9a-f]{40}", sha) for sha in (base, head)):
        raise ValueError("Invalid commit ID")
    current = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    if current != base:
        raise ValueError("Trusted checkout differs from the event base")
    auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    # Supply authentication to this one git process, never via argv or .git/config.
    subprocess.run(
        ["git", "fetch", "--quiet", "--no-tags", "--depth=1", "--no-recurse-submodules",
         "origin", f"refs/pull/{number}/head"],
        check=True, env={
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": f"http.{os.environ['GITHUB_SERVER_URL']}/.extraheader",
            "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {auth}",
        },
    )
    fetched = subprocess.check_output(["git", "rev-parse", "FETCH_HEAD"], text=True).strip()
    if fetched != head:
        raise ValueError("PR head changed after this event")


def read_issue(number, token):
    url = f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GITHUB_REPOSITORY']}/issues/{number}"
    request = Request(url)
    request.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with urlopen(request, timeout=20) as response:
            issue = json.load(response)
            if (response.geturl() == url and "pull_request" not in issue
                    and issue.get("number") == number):
                return issue.get("body") or ""
    except (OSError, ValueError):
        print("Issue could not be read. Acceptance evidence is unavailable.")
    return None


def main():
    token = os.environ.pop("GH_TOKEN")
    pr = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())["pull_request"]
    fetch_head(pr["number"], pr["base"]["sha"], pr["head"]["sha"], token)
    issue = linked_issue(pr.get("body"))
    if issue:
        body = read_issue(issue, token)
        if body is not None:
            snapshot = body.encode("utf-8")
            (Path(os.environ["RUNNER_TEMP"]) / "issue.md").write_bytes(snapshot)
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                print(f"issue={issue}", file=output)
                print(f"issue_sha256={hashlib.sha256(snapshot).hexdigest()}", file=output)
            return
    print("No unambiguous issue body. Continuing with regression checks.")


if __name__ == "__main__":
    main()
