"""Build neutral external toolchains for benchmark trials."""

from contextlib import contextmanager
import hashlib
from importlib import import_module
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from .pg_harness import _verify_pg16_binary, find_pg_bin
from .results import write_json
from .workspace import ARMS, HERE, REPO_ROOT, STARTER_EXCLUDES, assert_isolated, copy_input, copy_tree, outside_repo

NEUTRAL_README = "# SkyLang\n\nLoom and Forge command-line tools.\n"

# Keep platform, home and locale settings needed by the installed runtimes.
_SYSTEM_ENV = {
    "APPDATA", "COMSPEC", "HOME", "HOMEDRIVE", "HOMEPATH", "LANG", "LOCALAPPDATA", "PATHEXT",
    "PROGRAMDATA", "SYSTEMDRIVE", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "USER", "USERNAME",
    "USERPROFILE", "WINDIR", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
    "SSL_CERT_FILE", "SSL_CERT_DIR",
}


def _external_paths(value: str) -> list[str]:
    paths = []
    for entry in value.split(os.pathsep):
        path = Path(entry.strip('"'))
        if path.is_absolute() and not path.resolve().is_relative_to(REPO_ROOT):
            paths.append(str(path))
    return list(dict.fromkeys(paths))


def host_environment(tools: dict[str, str], *, cli: bool = False) -> dict[str, str]:
    allowed = _SYSTEM_ENV | ({"CODEX_HOME", "CLAUDE_CONFIG_DIR"} if cli else set())
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed or key.startswith("LC_")}
    if "VIRTUAL_ENV" in tools:
        env["VIRTUAL_ENV"] = str(outside_repo(Path(tools["VIRTUAL_ENV"])))
    node_paths = _external_paths(tools.get("NODE_PATH", ""))
    if node_paths:
        # Node resolves NODE_PATH at runtime. ts-node's type checker needs the corresponding types.
        modules = Path(node_paths[0])
        env["TS_NODE_COMPILER_OPTIONS"] = json.dumps({
            "baseUrl": str(modules),
            "typeRoots": [str(modules / "@types")],
            "paths": {"*": ["*", "@types/*"]},
        })
    return {
        **env,
        "PATH": os.pathsep.join(_external_paths(tools.get("PATH", os.defpath))),
        "NODE_PATH": os.pathsep.join(node_paths),
        "PYTHONPATH": "", "PYTHONNOUSERSITE": "1",
    }


def host_command(command: list[str], path: str, *, cwd: Path | None = None) -> list[str]:
    """Resolve on the child's PATH, including common Windows npm launchers."""
    target = Path(command[0])
    if not target.is_absolute() and os.path.dirname(command[0]):
        target = (cwd / target).resolve() if cwd else target.resolve()
    found = shutil.which(str(target), path=path)
    if found is None or not Path(found).is_absolute():
        raise FileNotFoundError(f"Executable unavailable on the host toolchain: {command[0]}")
    launcher = Path(found)
    outside_repo(launcher)
    if launcher.suffix.lower() not in {".cmd", ".bat"}:
        return [str(launcher), *command[1:]]
    native = launcher.with_suffix(".exe")
    if native.is_file():
        return [str(outside_repo(native)), *command[1:]]
    # An npm .cmd is a shell wrapper around an entry point from package.json.
    # Resolve that entry point directly to keep arguments out of cmd.exe.
    name = launcher.stem
    package = {
        "codex": "@openai/codex", "claude": "@anthropic-ai/claude-code", "npm": "npm",
        "tsc": "typescript", "ts-node": "ts-node",
    }.get(name, name)
    modules = (launcher.parent.parent if launcher.parent.name == ".bin" else launcher.parent / "node_modules")
    manifest = outside_repo(modules / package / "package.json")
    if not manifest.is_file():
        raise ValueError(f"Unsupported Windows batch launcher {launcher}; use a native executable or npm launcher")
    entry = json.loads(manifest.read_text(encoding="utf-8"))["bin"]
    script = outside_repo(manifest.parent / (entry[name] if isinstance(entry, dict) else entry))
    if not script.is_file() or not script.is_relative_to(manifest.parent):
        raise ValueError(f"Invalid npm entry point for {launcher}")
    if script.suffix.lower() == ".exe":
        return [str(script), *command[1:]]
    node = shutil.which("node", path=path)
    if not node or not Path(node).is_absolute():
        raise FileNotFoundError("Node.js is required for the npm launcher")
    return [str(outside_repo(Path(node))), str(script), *command[1:]]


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
    with TemporaryDirectory(prefix="stage1-toolchain-", dir=root) as work:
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
        destination = outside_repo(root / wheel.name)
        wheel.replace(destination)
        return destination


@contextmanager
def _provision_lock(path: Path):
    """Serialize installers for a cache without leaving a stale lock after a crash."""
    with path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _install(command: list[str], root: Path, env: dict[str, str]) -> None:
    subprocess.run(command, cwd=root, env=env, stdin=subprocess.DEVNULL, timeout=600, check=True)


def _node_manifest(arm: str) -> dict:
    starter = json.loads((HERE / "starters" / "typescript" / "package.json").read_text(encoding="utf-8"))
    dependencies = starter["dependencies"]
    if arm == "skylang":
        dependencies = {**dependencies, "express": "^5.2.1", "knex": "^3.3.0"}
        starter["devDependencies"]["@types/express"] = "^5.0.6"
    return {"name": "stage1-runtime", "version": "1.0.0", "private": True,
            "dependencies": dependencies, "devDependencies": starter["devDependencies"]}


def host_tools_dir(output_root: Path) -> Path:
    """Keep provisioned host toolchains outside the results root."""
    root = outside_repo(output_root)
    if not root.name or root == root.parent:
        raise ValueError(f"Output root must be a named directory: {root}")
    tools = outside_repo(root.parent / f"stage1-tools-{root.name}")
    if tools.is_relative_to(root) or root.is_relative_to(tools):
        raise ValueError(f"Toolchain cache overlaps output root: {tools}")
    return tools


def toolchain_source_digest() -> str:
    """Hash the SkyLang toolchain inputs so cached wheels rebuild on compiler changes."""
    h = hashlib.sha256()
    h.update(b"NEUTRAL_README\0")
    h.update(NEUTRAL_README.encode("utf-8"))
    for name in ("pyproject.toml", "LICENSE"):
        h.update(f"\0{name}\0".encode("utf-8"))
        h.update((REPO_ROOT / name).read_bytes())
    src_root = REPO_ROOT / "src" / "skylang"
    for entry in sorted(src_root.rglob("*")):
        if not entry.is_file():
            continue
        rel_parts = entry.relative_to(src_root).parts
        if any(p.lower() in STARTER_EXCLUDES or p.lower() == "__pycache__" for p in rel_parts):
            continue
        if entry.suffix == ".pyc":
            continue
        h.update(b"\0")
        h.update(entry.relative_to(src_root).as_posix().encode("utf-8"))
        h.update(b"\0")
        h.update(entry.read_bytes())
    return h.hexdigest()


def prepare_host_tools(output_root: Path, arm: str) -> dict[str, str]:
    """Provision and reuse the selected arm's standalone tools outside the checkout."""
    if arm not in ARMS:
        raise ValueError(f"Unknown arm: {arm}")
    root = outside_repo(host_tools_dir(output_root) / arm)
    root.mkdir(parents=True, exist_ok=True)
    path = os.pathsep.join(_external_paths(os.environ.get("PATH", os.defpath)))
    psql = find_pg_bin("psql", search_path=path)
    if psql is None:
        raise RuntimeError("PostgreSQL 16 client and server tools are required on PATH")
    psql = outside_repo(psql)
    _verify_pg16_binary(psql)
    env = host_environment({"PATH": os.pathsep.join((str(psql.parent), path))})
    env["npm_config_cache"] = str(outside_repo(root / ".npm-cache"))
    prefixes = []
    with _provision_lock(outside_repo(root / ".install.lock")):
        if arm in {"python", "skylang"}:
            venv = outside_repo(root / "venv")
            scripts = outside_repo(venv / ("Scripts" if os.name == "nt" else "bin"))
            python = outside_repo(scripts / ("python.exe" if os.name == "nt" else "python"))
            stamp = outside_repo(root / ".python-ready")
            expected_stamp = toolchain_source_digest() if arm == "skylang" else "python-v1"
            current_stamp = stamp.read_text(encoding="utf-8").strip() if stamp.is_file() else ""
            if current_stamp != expected_stamp or not python.is_file():
                stamp.unlink(missing_ok=True)
                if not python.is_file():
                    # Use the base interpreter when the harness itself runs in a checkout venv.
                    base = outside_repo(Path(sys._base_executable))
                    _install([str(base), "-m", "venv", "--copies", str(venv)], root, env)
                if arm == "skylang":
                    for stale in root.glob("skylang-*.whl"):
                        outside_repo(stale).unlink(missing_ok=True)
                    wheel = build_toolchain(root)
                    pip_args = [str(python), "-m", "pip", "install", "--force-reinstall", str(wheel)]
                else:
                    pip_args = [
                        str(python), "-m", "pip", "install",
                        "-r", str(HERE / "starters" / "python" / "requirements.txt"), "pytest", "httpx",
                    ]
                _install(pip_args, root, env)
                stamp.write_text(expected_stamp + "\n", encoding="utf-8")
            prefixes.append(str(scripts))
            env["VIRTUAL_ENV"] = str(venv)
        if arm in {"typescript", "skylang"}:
            manifest = _node_manifest(arm)
            modules = outside_repo(root / "node_modules")
            scripts = outside_repo(modules / ".bin")
            package_json = outside_repo(root / "package.json")
            outside_repo(root / "package-lock.json")
            stamp = outside_repo(root / ".node-ready")
            current = json.loads(package_json.read_text(encoding="utf-8")) if package_json.is_file() else None
            installed = all(outside_repo(modules / name / "package.json").is_file()
                            for name in manifest["dependencies"] | manifest["devDependencies"])
            if current != manifest or not installed or not stamp.is_file():
                stamp.unlink(missing_ok=True)
                write_json(package_json, manifest)
                command = host_command(["npm", "install", "--include=dev", "--prefer-offline",
                                        "--no-audit", "--no-fund"], env["PATH"])
                _install(command, root, env)
                stamp.touch()
            prefixes.append(str(scripts))
            env["NODE_PATH"] = str(modules)
    env["PATH"] = os.pathsep.join([*prefixes, env["PATH"]])
    return {key: env[key] for key in ("PATH", "NODE_PATH", "VIRTUAL_ENV", "PYTHONPATH", "PYTHONNOUSERSITE")
            if key in env}
