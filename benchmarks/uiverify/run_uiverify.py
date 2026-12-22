"""Build and drive a UIVerify Stage 0 arm against the PayoutRail reference."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmarks.agent_invariants.pg_harness import EphemeralPostgres
from benchmarks.payoutrail.oracle import check_v1
from benchmarks.payoutrail.run_payoutrail import TSCHECK, Stage0Service, prepare

from .oracle import DEFAULT_SEED, ROOT, run_oracle

ARMS = {"react": ROOT / "base" / "react", "reference": ROOT / "reference" / "react_console"}


def build_frontend(arm: Path, bundle: Path) -> Path:
    node = shutil.which("node")
    esbuild = ROOT / "node_modules" / "esbuild" / "bin" / "esbuild"
    if not node or not esbuild.is_file():
        raise RuntimeError("Node and npm --prefix benchmarks/uiverify ci are required")
    # esbuild can replace its bin script with a native binary during npm ci.
    subprocess.run(
        [node, "-e", "require('esbuild').buildSync(JSON.parse(process.argv[1]))", json.dumps({
            "entryPoints": [str((arm / "main.tsx").resolve())],
            "outfile": str(bundle.resolve()),
            "bundle": True,
            "format": "iife",
            "jsx": "automatic",
            "target": "es2022",
            "nodePaths": [str(ROOT / "node_modules")],
            "define": {"process.env.NODE_ENV": '"production"'},
        })],
        cwd=ROOT, check=True, timeout=60,
    )
    return bundle


@contextmanager
def prepared_backend():
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="uiverify_", dir=generated) as directory:
        yield prepare("reference", Path(directory))


@contextmanager
def backend(artifacts, logs: Path):
    with EphemeralPostgres() as database, Stage0Service("reference", artifacts, database, logs) as service:
        check_v1(service)
        yield service


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=ARMS, nargs="?", default="reference")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--two-tabs", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="uiverify_") as directory, prepared_backend() as artifacts:
        work = Path(directory)
        bundle = build_frontend(ARMS[args.arm], work / "bundle.js")
        with backend(artifacts, work) as service:
            report = run_oracle(service, bundle, seed=args.seed, two_tabs=args.two_tabs)
    print(json.dumps({"arm": args.arm, **report}, indent=2))
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
