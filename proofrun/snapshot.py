"""File snapshots for non-Git workspaces and the local agent workflow."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

EXCLUDE = {
    ".git", ".hg", ".svn", ".proofrun", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".tox", ".nox", ".venv", "node_modules",
}


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def prepare_state(directory: Path):
    if directory.is_symlink():
        raise ValueError(f"Refusing a symlink for the report directory: {directory}")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.name == ".proofrun":
        try:
            with (directory / ".gitignore").open("x", encoding="utf-8") as file:
                file.write("*\n")
        except FileExistsError:
            pass


def write_text(path: Path, text: str):
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        staged = Path(temp) / "new"
        staged.write_text(text, encoding="utf-8")
        staged.replace(path)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=2, ensure_ascii=True) + "\n")


def snapshot_files(root: Path, dest: Path | None = None) -> dict[str, str]:
    """Hash the actual staged bytes, including untracked files."""
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"Expected a project directory at {root}")
    if dest:
        dest.mkdir()

    def walk(directory):
        for file in sorted(directory.iterdir()):
            if file.name in EXCLUDE:
                continue
            rel = file.relative_to(root)
            if file.is_symlink():
                raise ValueError(f"Unsupported symlink: {rel}")
            if file.is_dir():
                if (file / "pyvenv.cfg").is_file():
                    continue
                if dest:
                    (dest / rel).mkdir()
                yield from walk(file)
            elif file.is_file():
                target = file
                if dest:
                    target = dest / rel
                    shutil.copy(file, target)
                digest = hashlib.sha256()
                with target.open("rb") as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(block)
                yield rel.as_posix(), digest.hexdigest()
            else:
                raise ValueError(f"Unsupported special file: {rel}")

    return dict(walk(root))


def diff(before, after):
    changes = []
    for path in sorted(before.keys() | after.keys()):
        if before.get(path) != after.get(path):
            status = "added" if path not in before else "deleted" if path not in after else "modified"
            changes.append({"path": path, "status": status})
    return changes


def load_baseline(state):
    base = state / "baseline"
    manifest = base / "manifest.json"
    if base.is_symlink() or manifest.is_symlink() or not manifest.is_file():
        raise ValueError("Missing baseline. Run proofrun snapshot before editing.")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1 or snapshot_files(base / "tree") != data.get("files"):
        raise ValueError("Invalid or modified baseline. Restore the original snapshot.")
    return data


def save_baseline(root, state, runner, replace):
    base = state / "baseline"
    if base.exists() or base.is_symlink():
        if not replace:
            raise ValueError("A baseline already exists. Use --replace for a new task.")
        load_baseline(state)
    with tempfile.TemporaryDirectory(dir=state) as temp:
        staged = Path(temp) / "baseline"
        staged.mkdir()
        files = snapshot_files(root, staged / "tree")
        collection = runner.run(staged / "tree", collect=True)
        if not collection["complete"] or collection["exit_code"] not in (0, 5):
            message = collection.get("error", "Collection failed")
            raise ValueError(f"{message}\n{collection.get('output_tail', '')}".strip())
        data = {"schema_version": 1, "created_at": timestamp(), "files": files, "collection": collection}
        write_json(staged / "manifest.json", data)
        previous = Path(temp) / "previous"
        if base.exists():
            base.rename(previous)
        try:
            staged.rename(base)
        except OSError:
            if previous.exists():
                previous.rename(base)
            raise
        (state / "report.json").unlink(missing_ok=True)
        return data
