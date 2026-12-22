import hashlib
import os
import subprocess

import pytest

from proofrun import git_tree
from proofrun.git_tree import export_commit


@pytest.fixture
def git(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)

    def run(*args, data=b""):
        return subprocess.check_output(["git", *args], cwd=repo, input=data).decode().strip()

    run("init", "-q")
    run("config", "user.name", "ProofRun")
    run("config", "user.email", "proofrun@example.invalid")
    return run


def tree(git, *entries):
    data = b"".join(f"{mode} {kind} {oid}\t{name}\0".encode() for mode, kind, oid, name in entries)
    return git("mktree", "-z", data=data)


def blob(git, name, data=b"", mode="100644"):
    return mode, "blob", git("hash-object", "-w", "--stdin", data=data), name


def test_commit_bytes_paths_and_revision_are_independent_of_checkout(git, tmp_path):
    repo, dest = tmp_path / "repo", tmp_path / "export"
    raw = b"\x00\x01\xff\r\n\n" * 200_000
    checks = repo / ".github/proofrun/7/checks.json"
    checks.parent.mkdir(parents=True)
    checks.write_bytes(b"[]")
    (repo / ".gitattributes").write_bytes(b"*.bin export-ignore\n")
    (repo / "with spaces.bin").write_bytes(raw)
    (repo / "run").touch()
    git("add", ".")
    git("update-index", "--chmod=+x", "run")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    checks.write_bytes(b"altered")
    git("commit", "-qam", "head")
    head = git("rev-parse", "HEAD")
    checks.write_bytes(b"uncommitted")
    git("replace", base, head)

    sha, hashes = export_commit(repo, "HEAD~1", dest)
    assert sha == base
    expected = {
        ".github/proofrun/7/checks.json": b"[]",
        ".gitattributes": b"*.bin export-ignore\n",
        "with spaces.bin": raw,
        "run": b"",
    }
    assert hashes == {name: hashlib.sha256(data).hexdigest() for name, data in expected.items()}
    assert {name: (dest / name).read_bytes() for name in hashes} == expected
    if os.name != "nt":
        assert (dest / "run").stat().st_mode & 0o111
    assert not (dest / ".git").exists()
    assert checks.read_bytes() == b"uncommitted"
    assert git("rev-parse", "HEAD") == head
    assert export_commit(repo, base, tmp_path / "exact") == (base, hashes)


@pytest.mark.parametrize("name", [
    "..", ".Git", "git~1", r"..\escape", "C:escape", "aux.txt", "file.", "bad\npath"
])
def test_rejects_unsafe_names(git, tmp_path, name):
    commit = git("commit-tree", tree(git, blob(git, name)))
    with pytest.raises(ValueError, match="Unsafe Git path"):
        export_commit(tmp_path / "repo", commit, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_rejects_aliased_directories_even_when_files_differ(git, tmp_path):
    entries = [("040000", "tree", tree(git, blob(git, name)), name) for name in ("Tests", "tests")]
    commit = git("commit-tree", tree(git, *entries))
    with pytest.raises(ValueError, match="Duplicate"):
        export_commit(tmp_path / "repo", commit, tmp_path / "out")


def test_rejects_symlinks_and_submodules(git, tmp_path):
    base = git("commit-tree", tree(git))
    for entry in (blob(git, "link", b"../outside", "120000"), ("160000", "commit", base, "vendor")):
        commit = git("commit-tree", tree(git, entry))
        with pytest.raises(ValueError, match="Unsupported Git entry"):
            export_commit(tmp_path / "repo", commit, tmp_path / "out")


def test_invalid_revisions_and_existing_destination(git, tmp_path):
    repo, dest = tmp_path / "repo", tmp_path / "out"
    root = tree(git, blob(git, "file"))
    for rev in (root, "--help", "HEAD:file", "unknown", ""):
        with pytest.raises(ValueError):
            export_commit(repo, rev, dest)
    dest.mkdir()
    (dest / "file").write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        export_commit(repo, git("commit-tree", root), dest)
    assert (dest / "file").read_bytes() == b"keep"


@pytest.mark.parametrize("limit", ["MAX_BYTES", "MAX_METADATA", "MAX_ENTRIES"])
def test_bounds_export(git, tmp_path, monkeypatch, limit):
    root = tree(git, blob(git, "a", b"123"), blob(git, "b", b"456"))
    commit = git("commit-tree", root)
    monkeypatch.setattr(git_tree, limit, 5 if limit == "MAX_BYTES" else 1)
    with pytest.raises(ValueError, match="limit"):
        export_commit(tmp_path / "repo", commit, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_failed_write_cleans_only_the_new_destination(git, tmp_path, monkeypatch):
    commit = git("commit-tree", tree(git, blob(git, "a"), blob(git, "b")))
    original = git_tree._write_blob

    def write(batch, path, oid, size):
        if path.name == "b":
            raise OSError("disk full")
        return original(batch, path, oid, size)

    monkeypatch.setattr(git_tree, "_write_blob", write)
    dest = tmp_path / "out"
    with pytest.raises(OSError, match="disk full"):
        export_commit(tmp_path / "repo", commit, dest)
    assert not dest.exists()
    assert (tmp_path / "repo" / ".git").is_dir()
