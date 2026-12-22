"""Build and run the PayoutRail Stage 0 arms without an agent."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import NAMESPACE_URL, uuid5

from benchmarks.agent_invariants.pg_harness import EphemeralPostgres
from benchmarks.agent_invariants.service import _port, _stop, _wait_ready
from skylang.build import build_project

from . import provider

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
TSCHECK = REPO / "tooling" / "tscheck"
ARMS = {
    "python": ROOT / "base" / "python",
    "typescript": ROOT / "base" / "typescript",
    "skylang": ROOT / "base" / "skylang",
    "reference": ROOT / "reference" / "skylang_payoutrail",
}
TENANTS = {
    f"payout-tenant-{i}": str(uuid5(NAMESPACE_URL, f"skylang:payoutrail:tenant:{i}"))
    for i in range(24)
}


def prepare(arm: str, work: Path) -> tuple[Path, Path, list[str]]:
    """Return the server directory, schema path, and command prefix."""
    if arm == "python":
        return ARMS[arm], ROOT / "base" / "schema.sql", [
            sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1",
        ]

    node = shutil.which("node")
    tsc = TSCHECK / "node_modules" / "typescript" / "bin" / "tsc"
    if not node or not tsc.is_file():
        raise RuntimeError("Node and npm --prefix tooling/tscheck ci are required")

    work.mkdir(parents=True, exist_ok=True)
    if arm == "typescript":
        dist = work
        shutil.copyfile(ARMS[arm] / "server.ts", dist / "rail.ts")
        schema = ROOT / "base" / "schema.sql"
    else:
        source = work / "source"
        shutil.copytree(ROOT / "loom", source)
        shutil.copyfile(ARMS[arm] / "main.lx", source / "main.lx")
        dist = work / "emitted"
        report = build_project(source, dist, use_cache=False)
        if report.halted:
            raise RuntimeError(f"{arm} build halted: {report.diagnostics}")
        shutil.copyfile(ROOT / "sky_server.ts", dist / "rail.ts")
        schema = dist / "schema.sql"
    shutil.copyfile(ROOT / "http.ts", dist / "http.ts")
    compiled = subprocess.run(
        [node, str(tsc), "rail.ts", "--target", "ES2022", "--module", "commonjs",
         "--esModuleInterop", "--skipLibCheck", "--outDir", "js"],
        cwd=dist, capture_output=True, text=True, timeout=90,
    )
    if compiled.returncode:
        raise RuntimeError(compiled.stdout + compiled.stderr)
    return dist, schema, [node, str(dist / "js" / "rail.js")]


class Stage0Service:
    def __init__(self, arm: str, prepared: tuple[Path, Path, list[str]], database: str, log_dir: Path):
        import psycopg2

        self.log = log_dir / "server.log"
        self.ledger = log_dir / "provider.sqlite3"
        provider.init(self.ledger)
        port = _port()
        self.url = f"http://127.0.0.1:{port}"
        self.cwd, schema, self.command = prepared
        if arm == "python":
            self.command = [*self.command, "--port", str(port)]
        extra_path = os.environ.get("PYTHONPATH")
        self.env = {
            **os.environ,
            "PORT": str(port),
            "DATABASE_URL": database,
            "PAYOUTRAIL_LEDGER": str(self.ledger),
            "PAYOUTRAIL_TENANTS": json.dumps(TENANTS),
            "PYTHONPATH": os.pathsep.join((str(REPO), extra_path)) if extra_path else str(REPO),
            "SKYLANG_PYTHON_BIN": sys.executable,
        }
        self.process = None
        with closing(psycopg2.connect(database)) as connection, connection:
            with connection.cursor() as cursor:
                cursor.execute(schema.read_text(encoding="utf-8"))

    def restart(self) -> None:
        if self.process is not None:
            _stop(self.process)
        with self.log.open("a", encoding="utf-8") as log:
            # The service has to observe its journal and PostgreSQL rows from
            # a fresh process after the pause fixture.
            self.process = subprocess.Popen(
                self.command, cwd=self.cwd, env=self.env, stdout=log, stderr=subprocess.STDOUT,
            )
        try:
            _wait_ready(self.url, self.process, seconds=30)
        except RuntimeError as exc:
            _stop(self.process)
            raise RuntimeError(f"{exc}\n{self.log.read_text(encoding='utf-8', errors='replace')}") from exc

    def __enter__(self):
        self.restart()
        return self

    def __exit__(self, *_):
        if self.process is not None:
            _stop(self.process)


def main() -> int:
    from .oracle import DEFAULT_SEED, check_v1, run_oracle

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=ARMS)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--fuzz-steps", type=int, default=400)
    args = parser.parse_args()
    if args.fuzz_steps < 1:
        parser.error("--fuzz-steps must be positive")
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="payoutrail_", dir=generated) as work, TemporaryDirectory() as logs:
        prepared = prepare(args.arm, Path(work))
        with EphemeralPostgres() as database, Stage0Service(args.arm, prepared, database, Path(logs)) as service:
            check_v1(service)
            report = run_oracle(service, seed=args.seed, fuzz_steps=args.fuzz_steps)
            print(json.dumps(report, indent=2))
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
