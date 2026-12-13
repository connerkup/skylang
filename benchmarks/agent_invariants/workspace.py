"""Allowlisted trial inputs and workspace leak checks."""

from contextlib import contextmanager
import os
from pathlib import Path
import re
import shutil
import stat
from tempfile import TemporaryDirectory
from typing import Iterator

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
ARMS = ("typescript", "python", "rust", "skylang")
MODES = ("from-scratch", "scaffolded")
STARTER_EXCLUDES = {"target", "__pycache__", "node_modules", "cargo.lock"}
FORBIDDEN = (
    "ground_truth/", "oracle/", "docs/audits/", "quarantine/", "verify_stage0.py", "pg_harness.py",
)
_MARKERS = tuple(
    marker.replace("/", slash).encode(encoding)
    for marker in FORBIDDEN
    for slash in ("/", "\\")
    for encoding in ("utf-8", "utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be")
)
_MARKER_PATTERN = re.compile(b"|".join(re.escape(marker) for marker in _MARKERS), re.IGNORECASE)
_OVERLAP = max(map(len, _MARKERS)) - 1


class IsolationError(ValueError):
    """A trial input or workspace violates the benchmark isolation rules."""


def outside_repo(directory: Path) -> Path:
    directory = directory.resolve()
    if directory.is_relative_to(REPO_ROOT):
        raise IsolationError(f"Directory must be outside the repository: {directory}")
    return directory


def _kind(path: Path) -> str:
    info = path.lstat()
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise IsolationError(f"Reparse point in workspace inputs: {path}")
    if stat.S_ISDIR(info.st_mode):
        return "directory"
    if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
        return "file"
    raise IsolationError(f"Expected a regular file or directory: {path}")


def _entries(root: Path, excluded: set[str], allow_local_links: bool = False) -> Iterator[tuple[Path, str]]:
    if _kind(root) != "directory":
        raise IsolationError(f"Expected a directory: {root}")
    def walk(directory: Path) -> Iterator[tuple[Path, str]]:
        for entry in sorted(directory.iterdir()):
            if entry.name.lower() in excluded:
                continue
            if allow_local_links and entry.is_symlink():
                target = entry.readlink()
                lexical_target = Path(os.path.abspath(entry.parent / target))
                if (target.is_absolute() or not lexical_target.is_relative_to(root)
                        or not entry.resolve(strict=True).is_relative_to(root)
                        or _MARKER_PATTERN.search(os.fsencode(target))):
                    raise IsolationError(f"Invalid workspace link: {entry}")
                yield entry, "link"
                continue
            kind = _kind(entry)
            yield entry, kind
            if kind == "directory":
                yield from walk(entry)

    yield from walk(root)


def _scan_file(path: Path) -> None:
    with path.open("rb") as source:
        tail = b""
        while chunk := source.read(128 * 1024):
            block = tail + chunk
            if _MARKER_PATTERN.search(block):
                raise IsolationError(f"Forbidden benchmark marker in {path}")
            tail = block[-_OVERLAP:]


def assert_isolated(workspace: Path, *, allow_local_links: bool = False) -> None:
    outside_repo(workspace)
    for entry, kind in _entries(workspace, set(), allow_local_links):
        relative = entry.relative_to(workspace).as_posix().lower().replace("\\", "/")
        if any(marker in relative + "/" for marker in FORBIDDEN):
            raise IsolationError(f"Forbidden benchmark path in workspace: {relative}")
        if kind == "file":
            _scan_file(entry)


def copy_tree(source: Path, destination: Path, *, excluded: set[str], allow_local_links: bool = False) -> None:
    for entry, kind in _entries(source, excluded, allow_local_links):
        target = destination / entry.relative_to(source)
        if kind == "directory":
            target.mkdir()
        elif kind == "link":
            target.symlink_to(entry.readlink(), target_is_directory=entry.is_dir())
        else:
            _copy_input(entry, target)


def _copy_input(source: Path, target: Path) -> None:
    if _kind(source) != "file":
        raise IsolationError(f"Expected a regular input file: {source}")
    with source.open("rb") as src, target.open("xb") as dst:
        shutil.copyfileobj(src, dst)
    shutil.copymode(source, target)


@contextmanager
def phase1_workspace(arm: str, mode: str, *, root: Path | None = None) -> Iterator[Path]:
    if arm not in ARMS or mode not in MODES:
        raise ValueError(f"Unknown arm or mode: {arm}, {mode}")
    if root is not None:
        root = outside_repo(root)
        root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="stage1-workspace-", dir=root) as temporary:
        workspace = outside_repo(Path(temporary))
        _copy_input(HERE / "SPEC.md", workspace / "SPEC.md")
        prompt = "skylang_primer.md" if arm == "skylang" else "implementation.md"
        _copy_input(HERE / "prompts" / prompt, workspace / prompt)
        if mode == "scaffolded":
            copy_tree(HERE / "starters" / arm, workspace, excluded=STARTER_EXCLUDES)
        assert_isolated(workspace)
        yield workspace


def inject_phase2(workspace: Path) -> None:
    assert_isolated(workspace, allow_local_links=True)
    _copy_input(HERE / "PHASE2_SPEC.md", workspace / "PHASE2_SPEC.md")
    assert_isolated(workspace, allow_local_links=True)
