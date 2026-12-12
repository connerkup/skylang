#!/usr/bin/env python3
"""Deterministic v1.0.0 benchmarks for SkyLang compiler, E3 kernel, and polyglot fabrics."""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from skylang.build import build_project  # noqa: E402
from skylang.loom.compile import compile_source  # noqa: E402
from skylang.project import compile_project  # noqa: E402

E3_BENCH_SRC = """\
system E3Bench:
  dof: 1
  entity Bucket:
    id: UUID
    qty: Quantity
    invariant nonneg: qty >= 0
  store Db: Relational<Bucket>
  contract Add(id: UUID, amt: Quantity):
    guarantee: Atomic
    require amt >= 1 else "MIN"
    require amt <= 1000 else "MAX"
    b = Db.get(Bucket, id) else "NF"
    require b.qty <= 1000000 else "CAP"
    b.qty = b.qty + amt
    Db.save(b)
"""


def _ms(times_s: list[float]) -> dict[str, float]:
    ms = [t * 1000.0 for t in times_s]
    return {
        "median_ms": round(statistics.median(ms), 2),
        "min_ms": round(min(ms), 2),
        "max_ms": round(max(ms), 2),
    }


def run_all(iterations: int = 3) -> dict[str, Any]:
    polyglot = ROOT / "examples" / "polyglot_control_plane"
    cold_times: list[float] = []
    warm_times: list[float] = []

    for _ in range(iterations):
        with tempfile.TemporaryDirectory() as td:
            # Copy polyglot_control_plane to a clean temp dir without .skylang-cache for cold timing
            dst = Path(td) / "poly"
            dst.mkdir()
            for item in polyglot.iterdir():
                if item.is_file():
                    (dst / item.name).write_bytes(item.read_bytes())
                elif item.is_dir() and item.name != ".skylang-cache":
                    (dst / item.name).mkdir()
                    for sub in item.iterdir():
                        if sub.is_file():
                            (dst / item.name / sub.name).write_bytes(sub.read_bytes())
            t0 = time.perf_counter()
            rep_cold, _ = compile_project(dst)
            cold_times.append(time.perf_counter() - t0)
            assert not rep_cold.halted

            t1 = time.perf_counter()
            rep_warm, _ = compile_project(dst)
            warm_times.append(time.perf_counter() - t1)
            assert not rep_warm.halted

    e3_only_times: list[float] = []
    z3_times: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        r0 = compile_source(E3_BENCH_SRC, run_surfaces=False, use_cache=False, no_z3=True)
        e3_only_times.append(time.perf_counter() - t0)
        assert not r0.halted

        t1 = time.perf_counter()
        r1 = compile_source(E3_BENCH_SRC, run_surfaces=False, use_cache=False, no_z3=False)
        z3_times.append(time.perf_counter() - t1)
        assert not r1.halted

    # Full build_project (Forge Wasm + TypeScript + SQL + Dockerfile emission)
    build_times: list[float] = []
    for _ in range(iterations):
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "dist"
            t0 = time.perf_counter()
            bres = build_project(polyglot, out_dir)
            build_times.append(time.perf_counter() - t0)
            assert not bres.halted

    return {
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "iterations": iterations,
        },
        "benchmarks": {
            "polyglot_control_plane_cold_compile": _ms(cold_times),
            "polyglot_control_plane_warm_cache": _ms(warm_times),
            "e3_kernel_only_no_z3": _ms(e3_only_times),
            "z3_verifier_enabled": _ms(z3_times),
            "build_project_polyglot_control_plane": _ms(build_times),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run deterministic SkyLang v1.0.0 benchmarks.")
    parser.add_argument("--iterations", type=int, default=3, help="Iterations per benchmark (default: 3)")
    parser.add_argument("--json", action="store_true", help="Print raw JSON output")
    args = parser.parse_args(argv)

    data = run_all(iterations=max(1, args.iterations))
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print(f"SkyLang v1.0.0 Benchmarks (Python {data['environment']['python']}, {data['environment']['iterations']} runs)")
        print()
        print("| Benchmark | Median (ms) | Min (ms) | Max (ms) |")
        print("|---|---:|---:|---:|")
        for name, stats in data["benchmarks"].items():
            print(f"| `{name}` | {stats['median_ms']} | {stats['min_ms']} | {stats['max_ms']} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
