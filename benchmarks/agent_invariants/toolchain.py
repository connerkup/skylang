"""Build a standalone SkyLang wheel with neutral package metadata."""

from importlib import import_module
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from .workspace import REPO_ROOT, STARTER_EXCLUDES, assert_isolated, copy_input, copy_tree, outside_repo

NEUTRAL_README = "# SkyLang\n\nLoom and Forge command-line tools.\n"


def stage_toolchain(source: Path) -> None:
    package = source / "src" / "skylang"
    package.mkdir(parents=True)
    copy_tree(REPO_ROOT / "src" / "skylang", package, excluded=STARTER_EXCLUDES)
    for name in ("pyproject.toml", "LICENSE"):
        copy_input(REPO_ROOT / name, source / name)
    # Setuptools embeds the readme from pyproject.toml in the installed distribution metadata.
    (source / "README.md").write_text(NEUTRAL_README, encoding="utf-8", newline="\n")
    assert_isolated(source)


def build_toolchain(output_root: Path) -> Path:
    root = outside_repo(output_root)
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="stage1-toolchain-") as work:
        source = outside_repo(Path(work)) / "source"
        stage_toolchain(source)
        wheel_dir = source.parent / "wheel"
        command = [sys.executable, "-m", "pip", "wheel", "--no-deps"]
        try:
            import_module("setuptools")
            import_module("wheel")
        except ImportError:
            pass
        else:
            command.append("--no-build-isolation")
        subprocess.run([*command, "--wheel-dir", str(wheel_dir), "."],
                       cwd=source, stdin=subprocess.DEVNULL, timeout=180, check=True)
        wheel, = wheel_dir.glob("skylang-*.whl")
        with ZipFile(wheel) as archive:
            metadata, = (name for name in archive.namelist() if name.endswith(".dist-info/METADATA"))
            raw = archive.read(metadata).decode("utf-8").replace("\r\n", "\n")
            if raw.partition("\n\n")[2].strip() != NEUTRAL_README.strip():
                raise RuntimeError("The SkyLang wheel does not contain the neutral package description")
        destination = root / wheel.name
        destination.write_bytes(wheel.read_bytes())
        return destination
