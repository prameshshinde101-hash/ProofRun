"""Materialize Git objects without a checkout, filters, hooks or export attributes."""

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import unicodedata

MAX_ENTRIES = 20_000
MAX_BYTES = 256 * 1024 * 1024
MAX_METADATA = 8 * 1024 * 1024
_OID = re.compile(rb"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_RESERVED = re.compile(r"con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9]")


def _read_git(options, args, limit):
    with subprocess.Popen(["git", "--no-replace-objects", *args], **options) as process:
        data = process.stdout.read(limit + 1)
        if len(data) > limit:
            process.kill()
            raise ValueError("Git metadata exceeds export limit")
        if process.wait():
            raise ValueError(f"Git {args[0]} failed. Check the repository and commit revision.")
        return data


def _path_key(name):
    # Check both separators, Windows aliases, and Unicode/case collisions on every host.
    key = unicodedata.normalize("NFKC", name).casefold()
    parts = key.split("/")
    if (len(parts) > 64 or key.count("/") != name.count("/") or not key.isprintable()
            or re.search(r'[\\:*?"<>|]', key)):
        raise ValueError(f"Unsafe Git path: {name!r}")
    for part in parts:
        if (not part or part.endswith((".", " ")) or part in {".git", "git~1"}
                or _RESERVED.fullmatch(part.partition(".")[0].rstrip())):
            raise ValueError(f"Unsafe Git path: {name!r}")
    return key


def _entries(data):
    # ls-tree -t lists directories before their children. Checking them too prevents
    # separate directories from being silently merged on a case-insensitive volume.
    if data.count(b"\0") > MAX_ENTRIES:
        raise ValueError("Git tree exceeds entry limit")
    seen = set()
    directories = {""}
    total = 0
    for record in data.split(b"\0")[:-1]:
        header, raw = record.split(b"\t", 1)
        if len(raw) > 4096:
            raise ValueError("Git path exceeds export limit")
        mode, kind, oid, size = header.split()
        name = raw.decode("utf-8")
        key = _path_key(name)
        if key in seen or name.rpartition("/")[0] not in directories:
            raise ValueError(f"Duplicate or inconsistent Git path: {name!r}")
        seen.add(key)
        if kind == b"tree" and mode == b"040000":
            directories.add(name)
            yield name, mode, oid, size
            continue
        if kind != b"blob" or mode not in (b"100644", b"100755") or not _OID.fullmatch(oid):
            raise ValueError(f"Unsupported Git entry (symlink, submodule or special file): {name!r}")
        total += int(size)
        if total > MAX_BYTES:
            raise ValueError("Git tree exceeds byte limit")
        yield name, mode, oid, size


def _write_blob(batch, path, oid, size):
    batch.stdin.write(oid + b"\n")
    batch.stdin.flush()
    if batch.stdout.readline(128) != oid + b" blob " + size + b"\n":
        raise ValueError("Unexpected Git object type or size")
    digest = hashlib.sha256()
    remaining = int(size)
    with path.open("xb") as file:
        while remaining:
            chunk = batch.stdout.read(min(remaining, 1024 * 1024))
            if not chunk:
                raise ValueError("Truncated Git blob")
            file.write(chunk)
            digest.update(chunk)
            remaining -= len(chunk)
    if batch.stdout.read(1) != b"\n":
        raise ValueError("Invalid Git batch response")
    return digest.hexdigest()


def export_commit(repo: Path, revision: str, dest: Path) -> tuple[str, dict[str, str]]:
    """Export an immutable commit to a new directory and hash the raw file bytes."""
    if not revision or revision.startswith("-") or ":" in revision:
        raise ValueError("Expected a Git commit revision")
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")
    for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY"):
        env.pop(var, None)
    options = dict(cwd=repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    resolve = ["rev-parse", "--verify", "--end-of-options", revision + "^{commit}"]
    commit = _read_git(options, resolve, 128).strip()
    if not _OID.fullmatch(commit):
        raise ValueError("Expected a single Git commit")
    sha = commit.decode("ascii")
    tree = _read_git(options, ["ls-tree", "-rltz", "--full-tree", sha], MAX_METADATA)
    entries = list(_entries(tree))
    hashes = {}
    dest.mkdir()
    try:
        command = ["git", "--no-replace-objects", "cat-file", "--batch"]
        with subprocess.Popen(command, stdin=subprocess.PIPE, **options) as batch:
            for name, mode, oid, size in entries:
                path = dest / name
                if mode == b"040000":
                    path.mkdir()
                    continue
                hashes[name] = _write_blob(batch, path, oid, size)
                if mode == b"100755":
                    path.chmod(0o755)
            batch.stdin.close()
            if batch.wait():
                raise ValueError("Git cat-file failed")
    except BaseException as error:
        shutil.rmtree(dest, ignore_errors=True)
        if isinstance(error, FileExistsError):
            raise ValueError("Git paths collide on the destination filesystem") from error
        raise
    return sha, hashes
