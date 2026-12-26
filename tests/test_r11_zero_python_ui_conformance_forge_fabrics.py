"""R11 tests: Zero-Python ui-conformance, Rust Forge-to-Wasm parity, and build asset bundling."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

BIN_EXT = ".exe" if os.name == "nt" else ""
SKYLANG_BIN = ROOT / "rust" / "target" / "release" / f"skylang{BIN_EXT}"
TSCHECK = ROOT / "tooling" / "tscheck"
ESBUILD = ROOT / "studio" / "node_modules" / "esbuild"
FIXTURES = ROOT / "tests" / "fixtures" / "screens"
NODE = shutil.which("node")

needs_skylang = pytest.mark.skipif(
    not SKYLANG_BIN.exists(),
    reason="build rust/target/release/skylang first",
)


def _zero_python_env() -> dict[str, str]:
    env: dict[str, str] = {"PATH": ""}
    for key in ("SystemRoot", "WINDIR"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def _node_env() -> dict[str, str]:
    node_dir = str(Path(NODE).resolve().parent) if NODE else ""
    env: dict[str, str] = {"PATH": node_dir}
    for key in ("SystemRoot", "WINDIR", "TEMP", "TMP"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def test_r11_ui_conformance_mjs_byte_identical() -> None:
    py_mjs = (ROOT / "src" / "skylang" / "ui_conformance.mjs").read_bytes()
    rs_mjs = (ROOT / "rust" / "crates" / "skylang-core" / "src" / "ui_conformance.mjs").read_bytes()
    assert rs_mjs == py_mjs


@needs_skylang
@pytest.mark.skipif(
    NODE is None or not (TSCHECK / "node_modules" / "jsdom").is_dir() or not ESBUILD.is_dir(),
    reason="Node and tooling/tscheck + studio npm deps required",
)
def test_r11_zero_python_ui_conformance_pass_and_mutant(tmp_path: Path) -> None:
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    workdir = generated / f"r11_uiconf_{os.getpid()}"
    if workdir.exists():
        shutil.rmtree(workdir)
    try:
        bld = subprocess.run(
            [str(SKYLANG_BIN), "build", str(FIXTURES / "payout_console.lx"), "--out", str(workdir), "--skip-verify", "--json"],
            capture_output=True,
            text=True,
            env=_zero_python_env(),
            timeout=30,
        )
        assert bld.returncode == 0, f"{bld.stdout}\n{bld.stderr}"
        assert (workdir / "ui_ir.json").is_file()
        assert (workdir / "screens" / "PayoutConsole.hooks.json").is_file()
        shutil.copyfile(FIXTURES / "payout_conformance.ts", workdir / "app.ts")

        def run_mutant(flag: bool) -> subprocess.CompletedProcess[str]:
            bundle = subprocess.run(
                [
                    NODE,
                    "-e",
                    """
const [esbuild, mutant] = process.argv.slice(1);
require(esbuild).buildSync({
  entryPoints: ["app.ts"], bundle: true, outfile: "app.js",
  define: { MUTANT: mutant, "process.env.NODE_ENV": '"production"' },
});
""",
                    str(ESBUILD),
                    json.dumps(flag),
                ],
                cwd=workdir,
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert bundle.returncode == 0, bundle.stderr
            return subprocess.run(
                [
                    str(SKYLANG_BIN),
                    "ui-conformance",
                    str(workdir),
                    "--bundle",
                    str(workdir / "app.js"),
                    "--seed",
                    "90",
                    "--sequences",
                    "200",
                    "--windows",
                    "2",
                ],
                capture_output=True,
                text=True,
                env=_node_env(),
                timeout=120,
            )

        ok_res = run_mutant(False)
        assert ok_res.returncode == 0, f"{ok_res.stdout}\n{ok_res.stderr}"
        assert "200/200 sequences passed (seed 90, 2 windows)" in ok_res.stdout

        bad_res = run_mutant(True)
        assert bad_res.returncode == 1, f"{bad_res.stdout}\n{bad_res.stderr}"
        assert "Event trace:" in bad_res.stderr
    finally:
        if workdir.exists():
            shutil.rmtree(workdir, ignore_errors=True)


@needs_skylang
@pytest.mark.skipif(NODE is None, reason="Node required for WebAssembly execution")
def test_r11_forge_wasm_differential_parity_with_python(tmp_path: Path) -> None:
    from skylang.clay.backend.wasm_compiler import compile_forge_module
    from skylang.forge.parser import parse_z_source

    cases = [
        ("multi_pack", ROOT / "examples" / "multi_fabric_showcase" / "packing.z"),
        ("clearing", ROOT / "examples" / "polyglot_control_plane" / "clearing_math.z"),
        ("tower_pack", ROOT / "examples" / "grid_control_tower" / "packing.z"),
        (
            "fee",
            ROOT / "benchmarks" / "agent_invariants" / "ground_truth" / "skylang_ref" / "phase2" / "fee_engine.z",
        ),
    ]

    for tag, zpath in cases:
        zsrc = zpath.read_text(encoding="utf-8")
        py_wasm = compile_forge_module(parse_z_source(zsrc))

        lx_path = tmp_path / f"{tag}.lx"
        z_copy = tmp_path / f"{tag}.z"
        z_copy.write_text(zsrc, encoding="utf-8")
        fn_decl = {
            "multi_pack": "fn calc_boxes(units: Int, cap: Int) -> Int",
            "clearing": "fn settled_fee(amount: Int, bps: Int) -> Int",
            "tower_pack": "fn pack_crates(units: Int, unit_weight_kg: Int, max_crate_kg: Int) -> Int",
            "fee": "fn compute_transfer_fee(amount: Int, daily_used: Int, daily_limit: Int) -> Int",
        }[tag]
        lx_path.write_text(
            f'system S_{tag} {{\n  forge Math from "./{tag}.z" {{\n    {fn_decl}\n  }}\n  entity E {{ id: UUID }}\n}}\n',
            encoding="utf-8",
        )
        out_dir = tmp_path / f"dist_{tag}"
        proc = subprocess.run(
            [str(SKYLANG_BIN), "build", str(lx_path), "--out", str(out_dir), "--skip-verify", "--json"],
            capture_output=True,
            text=True,
            env=_zero_python_env(),
            timeout=30,
        )
        assert proc.returncode == 0, f"{tag}: {proc.stdout}\n{proc.stderr}"
        rs_wasm_path = out_dir / "wasm" / "Math.wasm"
        assert rs_wasm_path.is_file()
        py_wasm_path = tmp_path / f"{tag}_py.wasm"
        py_wasm_path.write_bytes(py_wasm)

        js = r"""
const fs = require("fs");
const [tag, rsPath, pyPath] = process.argv.slice(1);
(async () => {
  const rsMod = await WebAssembly.instantiate(fs.readFileSync(rsPath), {});
  const pyMod = await WebAssembly.instantiate(fs.readFileSync(pyPath), {});
  const rs = rsMod.instance.exports;
  const py = pyMod.instance.exports;
  const eq = (name, args) => {
    const a = rs[name](...args);
    const b = py[name](...args);
    if (a !== b) throw new Error(`${tag}.${name}(${args.join(",")}) rs=${a} py=${b}`);
  };
  if (tag === "multi_pack") {
    eq("calc_boxes", [10n, 3n]);
    eq("calc_boxes", [9n, 3n]);
  } else if (tag === "clearing") {
    if (typeof rs.settled_fee === "function" && typeof py.settled_fee === "function") {
      eq("settled_fee", [10000n, 250n]);
    }
  } else if (tag === "tower_pack") {
    eq("pack_crates", [25n, 3n, 10n]);
    eq("tier_quote_minor", [10n, 1500n, 500n]);
    for (const ex of [rs, py]) {
      ex.reset_heap();
      const ptr = ex.alloc(32n);
      const dv = new DataView(ex.memory.buffer);
      dv.setBigInt64(Number(ptr), 4n, true);
      dv.setBigInt64(Number(ptr) + 8, 5n, true);
      dv.setBigInt64(Number(ptr) + 16, 3n, true);
      dv.setBigInt64(Number(ptr) + 24, 6n, true);
      ex._resPlan = ex.plan_multi_line(ptr, 2n, 20n);
      ex._resBin = ex.bin_pack_crates(ptr, 2n, 25n);
    }
    const rdv = new DataView(rs.memory.buffer);
    const pdv = new DataView(py.memory.buffer);
    for (const off of [0, 8, 16]) {
      const a = rdv.getBigInt64(Number(rs._resPlan) + off, true);
      const b = pdv.getBigInt64(Number(py._resPlan) + off, true);
      if (a !== b) throw new Error(`plan_multi_line off=${off} rs=${a} py=${b}`);
    }
    if (rs._resBin !== py._resBin) throw new Error(`bin_pack_crates rs=${rs._resBin} py=${py._resBin}`);
  } else if (tag === "fee") {
    eq("compute_transfer_fee", [50000n, 10000n, 100000n]);
    eq("recompute_partial_fee", [1200n, 5000n, 10000n]);
  }
  console.log("PARITY_OK", tag);
})().catch((e) => { console.error(e); process.exit(1); });
"""
        run = subprocess.run(
            [NODE, "-e", js, tag, str(rs_wasm_path), str(py_wasm_path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert run.returncode == 0, f"{tag} parity failed:\n{run.stdout}\n{run.stderr}"


@needs_skylang
def test_r11_build_bundles_forge_wasm_and_fabrics_across_targets(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    (proj / "fabrics" / "Hasher").mkdir(parents=True)
    (proj / "fabrics" / "Pricer").mkdir(parents=True)
    (proj / "math.z").write_text("pub fn mul2(x: i64) -> i64 { return x * 2; }\n", encoding="utf-8")
    (proj / "fabrics" / "Hasher" / "Cargo.toml").write_text(
        '[package]\nname = "hasher-fab"\nversion = "0.1.0"\nedition = "2021"\n',
        encoding="utf-8",
    )
    (proj / "fabrics" / "Hasher" / "src").mkdir()
    (proj / "fabrics" / "Hasher" / "src" / "main.rs").write_text(
        'fn main() { println!("{{\\"ok\\":true,\\"value\\":42}}"); }\n',
        encoding="utf-8",
    )
    (proj / "fabrics" / "Pricer" / "requirements.txt").write_text("# stdlib\n", encoding="utf-8")
    (proj / "fabrics" / "Pricer" / "pricer.py").write_text("def price(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    (proj / "main.lx").write_text(
        """system BundleSys {
  forge Math from "./math.z" {
    fn mul2(x: Int) -> Int
  }
  fabric Hasher (rust) from "./fabrics/Hasher/src/main.rs" {
    fn digest(x: Int) -> Int
  }
  fabric Pricer (python) from "./fabrics/Pricer/pricer.py" {
    fn price(x: Int) -> Int
  }
  entity Item {
    id: UUID
  }
}
""",
        encoding="utf-8",
    )

    for tgt in ("node", "rust", "go"):
        out = tmp_path / f"out_{tgt}"
        proc = subprocess.run(
            [
                str(SKYLANG_BIN),
                "build",
                str(proj),
                "--target",
                tgt,
                "--out",
                str(out),
                "--skip-verify",
                "--no-compile-fabrics",
                "--json",
            ],
            capture_output=True,
            text=True,
            env=_zero_python_env(),
            timeout=30,
        )
        assert proc.returncode == 0, f"{tgt}: {proc.stdout}\n{proc.stderr}"
        assert (out / "wasm" / "Math.wasm").is_file()
        assert (out / "fabrics" / "Hasher" / "main.rs").is_file()
        assert (out / "fabrics" / "Hasher" / "Cargo.toml").is_file()
        assert (out / "fabrics" / "Pricer" / "pricer.py").is_file()
        assert (out / "fabrics" / "Pricer" / "requirements.txt").is_file()
        manifest = json.loads((out / "build_manifest.json").read_text(encoding="utf-8"))
        assert "Math" in manifest["wasm"] and manifest["wasm"]["Math"].startswith("sha256:")
        assert {f["name"] for f in manifest["fabrics"]} == {"Hasher", "Pricer"}
        if tgt == "node":
            assert "getFabricMetrics" in (out / "routers.ts").read_text(encoding="utf-8")
            assert "requirements.txt" in (out / "Dockerfile").read_text(encoding="utf-8")

    # Missing fabric file fails closed with LXF001
    bad = tmp_path / "bad_proj"
    bad.mkdir()
    (bad / "main.lx").write_text(
        'system Bad { fabric Missing (python) from "./missing.py" { fn f(x: Int) -> Int } entity E { id: UUID } }\n',
        encoding="utf-8",
    )
    bad_out = tmp_path / "bad_out"
    bad_proc = subprocess.run(
        [str(SKYLANG_BIN), "build", str(bad), "--out", str(bad_out), "--skip-verify", "--json"],
        capture_output=True,
        text=True,
        env=_zero_python_env(),
        timeout=30,
    )
    assert bad_proc.returncode == 2
    assert "LXF001" in bad_proc.stdout
