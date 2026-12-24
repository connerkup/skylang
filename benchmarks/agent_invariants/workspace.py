"""Allowlisted trial inputs and workspace leak checks."""

from contextlib import contextmanager
import os
from pathlib import Path, PurePosixPath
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
POST_AGENT_FORBIDDEN = (
    "benchmarks/agent_invariants/", "oracle/suite.py", "ground_truth/", "docs/audits/",
    "quarantine/", "verify_stage0.py", "pg_harness.py",
)
POST_AGENT_EXCLUDES = {"node_modules", "target", ".venv", "venv", "__pycache__"}
_CONTAINER_RUNTIME_ROOTS = {"usr", "bin", "sbin", "lib", "lib64", "opt"}


def _marker_pattern(markers: tuple[str, ...]) -> tuple[re.Pattern[bytes], int]:
    encoded = [
        marker.replace("/", slash).encode(encoding)
        for marker in markers
        for slash in ("/", "\\")
        for encoding in ("utf-8", "utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be")
    ]
    return re.compile(b"|".join(map(re.escape, encoded)), re.IGNORECASE), max(map(len, encoded)) - 1


_INPUT_SCAN = _marker_pattern(FORBIDDEN)
_POST_AGENT_SCAN = _marker_pattern(POST_AGENT_FORBIDDEN)


class IsolationError(ValueError):
    """A trial input or workspace violates the benchmark isolation rules."""


def outside_repo(directory: Path) -> Path:
    directory = directory.resolve()
    if directory.is_relative_to(REPO_ROOT):
        raise IsolationError(f"Directory must be outside the repository: {directory}")
    return directory


def _kind(path: Path, *, post_agent: bool = False) -> str:
    info = path.lstat()
    if post_agent and stat.S_ISLNK(info.st_mode):
        return "link"
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise IsolationError(f"Reparse point in workspace: {path}")
    if stat.S_ISDIR(info.st_mode):
        return "directory"
    if stat.S_ISREG(info.st_mode) and (post_agent or info.st_nlink == 1):
        return "file"
    raise IsolationError(f"Expected a regular file or directory: {path}")


def _entries(root: Path, excluded: set[str], *, post_agent: bool = False) -> Iterator[tuple[Path, str]]:
    if _kind(root) != "directory":
        raise IsolationError(f"Expected a directory: {root}")

    def walk(directory: Path) -> Iterator[tuple[Path, str]]:
        for entry in sorted(directory.iterdir()):
            if entry.name.lower() in excluded:
                continue
            kind = _kind(entry, post_agent=post_agent)
            yield entry, kind
            if kind == "directory":
                yield from walk(entry)

    return walk(root)


def _scan_file(path: Path, scan: tuple[re.Pattern[bytes], int]) -> None:
    pattern, overlap = scan
    with path.open("rb") as source:
        tail = b""
        while chunk := source.read(128 * 1024):
            block = tail + chunk
            if pattern.search(block):
                raise IsolationError(f"Forbidden benchmark marker in {path}")
            tail = block[-overlap:]


def assert_isolated(workspace: Path) -> None:
    """Apply the full marker and file-type checks to staged harness inputs."""
    entries = _entries(workspace, set())
    outside_repo(workspace)
    for entry, kind in entries:
        relative = entry.relative_to(workspace).as_posix().lower().replace("\\", "/")
        if any(marker in relative + "/" for marker in FORBIDDEN):
            raise IsolationError(f"Forbidden benchmark path in workspace: {relative}")
        if kind == "file":
            _scan_file(entry, _INPUT_SCAN)


def copy_tree(source: Path, destination: Path, *, excluded: set[str]) -> None:
    for entry, kind in _entries(source, excluded):
        target = destination / entry.relative_to(source)
        if kind == "directory":
            target.mkdir()
        else:
            copy_input(entry, target)


def copy_input(source: Path, target: Path, *, scan: bool = False) -> None:
    if _kind(source) != "file":
        raise IsolationError(f"Expected a regular input file: {source}")
    if scan:
        _scan_file(source, _INPUT_SCAN)
    _copy_file(source, target)


def _copy_file(source: Path, target: Path) -> None:
    with source.open("rb") as src, target.open("xb") as dst:
        shutil.copyfileobj(src, dst)
    shutil.copymode(source, target)


def _submission_link(entry: Path, root: Path, relative: Path) -> str:
    # Interpret the target lexically. Docker runtime paths refer to the container.
    raw = os.readlink(entry)
    target = Path(raw)
    lexical = Path(os.path.abspath(root / relative.parent / target))
    pattern, _ = _POST_AGENT_SCAN
    if lexical.is_relative_to(REPO_ROOT) or pattern.search(os.fsencode(raw.replace("\\", "/") + "/")):
        raise IsolationError(f"Invalid workspace link: {entry}")
    if not target.anchor and lexical.is_relative_to(root):
        if not pattern.search(os.fsencode(lexical.relative_to(root).as_posix() + "/")):
            return raw
    parts = PurePosixPath(raw).parts
    if (len(parts) >= 2 and parts[0] == "/" and parts[1] in _CONTAINER_RUNTIME_ROOTS
            and ".." not in parts and "\\" not in raw):
        return raw
    raise IsolationError(f"Invalid workspace link: {entry}")


def _submission_entries(workspace: Path) -> Iterator[tuple[Path, str, str | None]]:
    entries = _entries(workspace, set(), post_agent=True)
    root = outside_repo(workspace)
    for entry, kind in entries:
        relative = entry.relative_to(workspace)
        directories = relative.parts if kind == "directory" else relative.parts[:-1]
        if not any(part.lower() in POST_AGENT_EXCLUDES for part in directories):
            path = relative.as_posix().lower().replace("\\", "/") + "/"
            if any(marker in path for marker in POST_AGENT_FORBIDDEN):
                raise IsolationError(f"Forbidden benchmark path in workspace: {relative}")
            if kind == "file":
                _scan_file(entry, _POST_AGENT_SCAN)
        link = _submission_link(entry, root, relative) if kind == "link" else None
        yield entry, kind, link


def validate_submission(workspace: Path) -> None:
    """Check agent output, including links inside dependency and build trees."""
    for _ in _submission_entries(workspace):
        pass


def validate_transcript(stdout: str, stderr: str, *, output_root: Path | None = None) -> None:
    """Invalidate host CLI runs that mention hidden inputs, the source checkout, or results."""
    extra = (outside_repo(output_root).as_posix().casefold(),) if output_root is not None else ()
    markers = (REPO_ROOT.as_posix().casefold(), *extra, *POST_AGENT_FORBIDDEN)
    for name, transcript in (("stdout", stdout), ("stderr", stderr)):
        # JSON event streams escape Windows path separators.
        normalized = re.sub(r"[/\\]+", "/", transcript).casefold()
        if any(marker in normalized for marker in markers):
            raise IsolationError(f"Forbidden benchmark marker in agent {name}")


def snapshot_submission(workspace: Path, destination: Path) -> None:
    """Validate and copy an agent workspace into a disposable service directory."""
    for entry, kind, link in _submission_entries(workspace):
        target = destination / entry.relative_to(workspace)
        if kind == "directory":
            target.mkdir()
        elif link is not None:
            attributes = getattr(entry.lstat(), "st_file_attributes", 0)
            os.symlink(link, target, target_is_directory=bool(attributes & stat.FILE_ATTRIBUTE_DIRECTORY))
        else:
            _copy_file(entry, target)


@contextmanager
def phase1_workspace(arm: str, mode: str, *, root: Path | None = None) -> Iterator[Path]:
    if arm not in ARMS or mode not in MODES:
        raise ValueError(f"Unknown arm or mode: {arm}, {mode}")
    if root is not None:
        root = outside_repo(root)
        root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="stage1-workspace-", dir=root) as temporary:
        workspace = outside_repo(Path(temporary))
        copy_input(HERE / "SPEC.md", workspace / "SPEC.md")
        prompt = "skylang_primer.md" if arm == "skylang" else "implementation.md"
        copy_input(HERE / "prompts" / prompt, workspace / prompt)
        if mode == "scaffolded":
            copy_tree(HERE / "starters" / arm, workspace, excluded=STARTER_EXCLUDES)
        assert_isolated(workspace)
        yield workspace


def inject_phase2(workspace: Path) -> None:
    validate_submission(workspace)
    copy_input(HERE / "PHASE2_SPEC.md", workspace / "PHASE2_SPEC.md", scan=True)
