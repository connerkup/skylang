"""Developer onboarding helpers (`skylang init` and `skylang doctor`)."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional


_TEMPLATES = ("loom-forge", "e3")


def _derive_system_name(raw_name: str) -> str:
    tokens = [tok for tok in re.split(r"[^A-Za-z0-9]+", raw_name.strip()) if tok]
    if not tokens:
        return "StarterSystem"
    joined = "".join(tok[:1].upper() + tok[1:] for tok in tokens)
    joined = re.sub(r"[^A-Za-z0-9_]", "", joined)
    if not joined:
        return "StarterSystem"
    if joined[0].isdigit():
        return f"App{joined}"
    return joined


def _loom_forge_files(sys_name: str) -> Dict[str, str]:
    fee_z = """fn settled_fee(amount: Quantity, bps: Quantity) -> Quantity
  requires amount >= 0 && amount <= 100000 && bps >= 0 && bps <= 500
  ensures result >= 0 && result <= amount
{
  let fee: Quantity = (amount * bps) / 10000;
  return fee;
}
"""
    main_lx = f"""system {sys_name}:
  principal Operator:
    id: UUID
    orgId: UUID
    role: Enum(Member, Admin)

  forge FeeMath from "./fee_math.z":
    fn settled_fee(amount: Quantity, bps: Quantity) -> Quantity
      requires amount >= 0 && amount <= 100000 && bps >= 0 && bps <= 500
      ensures result >= 0 && result <= amount

  entity Account:
    id: UUID
    orgId: UUID
    balance: Quantity
    reserved: Quantity
    status: Enum(Open, Frozen, Closed)

    transitions status:
      Open -> Frozen | Closed
      Frozen -> Open | Closed

    invariant nonneg_bal: balance >= 0
    invariant nonneg_res: reserved >= 0

  store Db: Relational<Account>
  policy tenant_isolation on Account: actor.orgId == row.orgId || actor.role == Admin

  contract SettleTransfer(actor: Operator, acct_id: UUID, amount: Quantity, bps: Quantity):
    guarantee: Atomic
    require amount >= 0 && amount <= 100000 else "BAD_AMOUNT"
    require bps >= 0 && bps <= 500 else "BAD_BPS"
    acct = Db.get(Account, acct_id) else "NO_ACCT"
    require actor.orgId == acct.orgId || actor.role == Admin else "FORBIDDEN"
    require acct.balance >= amount else "INSUFFICIENT_FUNDS"
    require acct.balance <= 1000000 else "BAL_CAP"
    require acct.reserved >= 0 && acct.reserved <= 1000000 else "RES_CAP"
    let fee: Quantity = FeeMath.settled_fee(amount, bps)
    acct.balance = acct.balance - amount
    acct.reserved = acct.reserved + fee
    Db.save(acct)

  contract FreezeAccount(actor: Operator, acct_id: UUID):
    guarantee: Atomic
    acct = Db.get(Account, acct_id) else "NO_ACCT"
    require actor.role == Admin else "ADMIN_ONLY"
    require acct.status == Open else "NOT_OPEN"
    acct.status = Frozen
    Db.save(acct)
"""
    readme = f"""# {sys_name}

Verified SkyLang Loom + Forge starter project (`loom-forge` template).

## Commands

```bash
skylang doctor
skylang check .
skylang build . --out dist
skylang verify-cert dist/proof_cert.json --source .
```
"""
    gitignore = """dist/
out/
node_modules/
.skylang_cache/
"""
    return {
        "fee_math.z": fee_z,
        "main.lx": main_lx,
        ".gitignore": gitignore,
        "README.md": readme,
    }


def _e3_starter_files(sys_name: str) -> Dict[str, str]:
    main_lx = f"""system {sys_name}:
  principal Operator:
    id: UUID
    orgId: UUID
    role: Enum(Member, Admin)

  entity Account:
    id: UUID
    orgId: UUID
    balance: Quantity
    status: Enum(Open, Frozen, Closed)

    transitions status:
      Open -> Frozen | Closed
      Frozen -> Open | Closed

    invariant nonneg_bal: balance >= 0

  store Db: Relational<Account>
  policy tenant_isolation on Account: actor.orgId == row.orgId || actor.role == Admin

  contract Deposit(actor: Operator, acct_id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 && amount <= 10000 else "BAD_AMOUNT"
    acct = Db.get(Account, acct_id) else "NO_ACCT"
    require actor.orgId == acct.orgId || actor.role == Admin else "FORBIDDEN"
    require acct.balance <= 1000000 else "BAL_CAP"
    acct.balance += amount
    Db.save(acct)

  contract FreezeAccount(actor: Operator, acct_id: UUID):
    guarantee: Atomic
    acct = Db.get(Account, acct_id) else "NO_ACCT"
    require actor.role == Admin else "ADMIN_ONLY"
    require acct.status == Open else "NOT_OPEN"
    acct.status = Frozen
    Db.save(acct)
"""
    readme = f"""# {sys_name}

Zero-Z3 constructive E3 SkyLang starter project (`e3` template).

## Commands

```bash
skylang check --no-z3 --require-e3 .
skylang build . --out dist
skylang verify-cert dist/proof_cert.json --strict-no-oracle --source .
```
"""
    gitignore = """dist/
out/
node_modules/
.skylang_cache/
"""
    return {
        "main.lx": main_lx,
        ".gitignore": gitignore,
        "README.md": readme,
    }


def init_project(
    target_dir: Path,
    *,
    name: Optional[str] = None,
    template: str = "loom-forge",
    force: bool = False,
) -> Dict[str, Any]:
    """Scaffold a verified SkyLang starter project in `target_dir`."""
    if template not in _TEMPLATES:
        raise ValueError(f"unknown template {template!r}; expected one of {', '.join(_TEMPLATES)}")
    dest = Path(target_dir).resolve()
    sys_name = _derive_system_name(name if name is not None else dest.name)
    files = _loom_forge_files(sys_name) if template == "loom-forge" else _e3_starter_files(sys_name)
    if not force:
        for rel in files:
            cand = dest / rel
            if cand.exists():
                raise FileExistsError(f"refusing to overwrite existing file {cand} (pass --force to overwrite)")
    dest.mkdir(parents=True, exist_ok=True)
    written: List[str] = []
    for rel, content in files.items():
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
        written.append(rel)
    return {
        "dir": str(dest),
        "system": sys_name,
        "template": template,
        "files": written,
    }


def _probe_cmd(cmd: List[str]) -> Optional[str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    out = (proc.stdout or proc.stderr or "").strip()
    return out.splitlines()[0].strip() if out else ""


def _parse_major_minor(text: str) -> Optional[tuple[int, int]]:
    m = re.search(r"(\d+)\.(\d+)", text)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def _find_native_bin(name: str, repo_root: Path) -> Optional[Path]:
    ext = ".exe" if os.name == "nt" else ""
    for profile in ("release", "debug"):
        cand = repo_root / "rust" / "target" / profile / f"{name}{ext}"
        if cand.is_file():
            return cand
    found = shutil.which(name)
    return Path(found) if found else None


def run_doctor(*, strict: bool = False, repo_root: Optional[Path] = None) -> Dict[str, Any]:
    """Inspect Python, Z3, Node, Rust/Cargo/wasm32, native binaries, and PostgreSQL toolchains."""
    root = repo_root or Path(__file__).resolve().parents[2]
    checks: List[Dict[str, Any]] = []

    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_ok = sys.version_info >= (3, 10)
    checks.append({
        "name": "python",
        "category": "required",
        "status": "ok" if py_ok else "fail",
        "version": py_ver,
        "path": sys.executable,
        "detail": f"Python {py_ver}",
        "hint": "" if py_ok else "Install Python >= 3.10",
    })

    try:
        import lark  # type: ignore

        lark_ver = getattr(lark, "__version__", "unknown")
        checks.append({
            "name": "lark",
            "category": "required",
            "status": "ok",
            "version": lark_ver,
            "path": getattr(lark, "__file__", ""),
            "detail": f"lark {lark_ver}",
            "hint": "",
        })
    except Exception:
        checks.append({
            "name": "lark",
            "category": "required",
            "status": "fail",
            "version": None,
            "path": None,
            "detail": "lark not installed",
            "hint": "Run: pip install 'lark[interegular]>=1.2'",
        })

    try:
        import z3  # type: ignore

        z3_ver = z3.get_version_string() if hasattr(z3, "get_version_string") else "unknown"
        checks.append({
            "name": "z3",
            "category": "required",
            "status": "ok",
            "version": z3_ver,
            "path": getattr(z3, "__file__", ""),
            "detail": f"z3-solver {z3_ver}",
            "hint": "",
        })
    except Exception:
        checks.append({
            "name": "z3",
            "category": "required",
            "status": "fail",
            "version": None,
            "path": None,
            "detail": "z3-solver not installed",
            "hint": "Run: pip install z3-solver (or pass --no-z3 to use the constructive E3 kernel)",
        })

    node_path = shutil.which("node")
    npm_path = shutil.which("npm")
    node_ver = _probe_cmd([node_path, "--version"]) if node_path else None
    if node_path and node_ver:
        parsed = _parse_major_minor(node_ver)
        node_ok = parsed is not None and parsed[0] >= 20
        npm_note = f", npm={npm_path}" if npm_path else ", npm missing"
        checks.append({
            "name": "node",
            "category": "optional",
            "status": "ok" if node_ok else "warn",
            "version": node_ver.lstrip("v"),
            "path": node_path,
            "detail": f"node {node_ver}{npm_note}",
            "hint": "" if node_ok else "Upgrade to Node >= 20 LTS for generated Express/TypeScript runtimes",
        })
    else:
        checks.append({
            "name": "node",
            "category": "optional",
            "status": "warn",
            "version": None,
            "path": None,
            "detail": "node not found on PATH",
            "hint": "Install Node >= 20 LTS (https://nodejs.org) to build/run emitted TypeScript services",
        })

    rustc_path = shutil.which("rustc")
    cargo_path = shutil.which("cargo")
    rustc_ver = _probe_cmd([rustc_path, "--version"]) if rustc_path else None
    cargo_ver = _probe_cmd([cargo_path, "--version"]) if cargo_path else None
    if rustc_ver and cargo_ver:
        checks.append({
            "name": "rust",
            "category": "optional",
            "status": "ok",
            "version": rustc_ver,
            "path": cargo_path,
            "detail": f"{rustc_ver}; {cargo_ver}",
            "hint": "",
        })
    else:
        checks.append({
            "name": "rust",
            "category": "optional",
            "status": "warn",
            "version": None,
            "path": cargo_path or rustc_path,
            "detail": "rustc/cargo not found on PATH",
            "hint": "Install Rust stable via https://rustup.rs/ to build native E3/LSP binaries",
        })

    rustup_path = shutil.which("rustup")
    wasm_ok = False
    if rustup_path:
        try:
            proc = subprocess.run([rustup_path, "target", "list", "--installed"], capture_output=True, text=True, timeout=5)
            targets = proc.stdout.splitlines() if proc.returncode == 0 else []
            wasm_ok = "wasm32-unknown-unknown" in targets
        except (OSError, subprocess.TimeoutExpired):
            wasm_ok = False
    checks.append({
        "name": "wasm32",
        "category": "optional",
        "status": "ok" if wasm_ok else "warn",
        "version": "wasm32-unknown-unknown" if wasm_ok else None,
        "path": rustup_path,
        "detail": "wasm32-unknown-unknown installed" if wasm_ok else "wasm32-unknown-unknown target missing",
        "hint": "" if wasm_ok else "Run: rustup target add wasm32-unknown-unknown",
    })

    native_bin = _find_native_bin("skylang-native", root)
    verify_bin = _find_native_bin("skylang-verify", root)
    bins_ok = native_bin is not None and verify_bin is not None
    checks.append({
        "name": "native-binaries",
        "category": "optional",
        "status": "ok" if bins_ok else "warn",
        "version": None,
        "path": str(native_bin or verify_bin) if (native_bin or verify_bin) else None,
        "detail": (
            f"skylang-native={native_bin}, skylang-verify={verify_bin}"
            if bins_ok
            else f"missing: {', '.join(n for n, p in (('skylang-native', native_bin), ('skylang-verify', verify_bin)) if p is None)}"
        ),
        "hint": "" if bins_ok else "Run: cargo build --release --manifest-path rust/Cargo.toml --workspace",
    })

    psql_path = shutil.which("psql")
    psql_ver = _probe_cmd([psql_path, "--version"]) if psql_path else None
    if psql_path and psql_ver:
        parsed_pg = _parse_major_minor(psql_ver)
        pg_ok = parsed_pg is not None and parsed_pg[0] >= 16
        checks.append({
            "name": "postgres",
            "category": "optional",
            "status": "ok" if pg_ok else "warn",
            "version": psql_ver,
            "path": psql_path,
            "detail": psql_ver,
            "hint": "" if pg_ok else "PostgreSQL >= 16 is recommended for emitted migrations and runtime",
        })
    else:
        checks.append({
            "name": "postgres",
            "category": "optional",
            "status": "warn",
            "version": None,
            "path": None,
            "detail": "psql not found on PATH",
            "hint": "Install PostgreSQL 16 (or run postgres:16-alpine via Docker) for live DB integration",
        })

    ok = all(c["status"] == "ok" for c in checks if strict or c["category"] == "required")
    return {"ok": ok, "strict": strict, "checks": checks}


def format_doctor_report(report: Dict[str, Any]) -> str:
    """Format `run_doctor` output cleanly for terminal reading."""
    tag = {"ok": "OK  ", "warn": "WARN", "fail": "FAIL"}
    lines: List[str] = []
    for c in report["checks"]:
        badge = tag.get(c["status"], c["status"].upper())
        lines.append(f"[{badge}] {c['name']} ({c['category']}): {c['detail']}")
        if c.get("hint"):
            lines.append(f"       hint: {c['hint']}")
    summary = "ready" if report["ok"] else ("strict checks failed" if report["strict"] else "required checks failed")
    lines.append(f"Summary: {summary} ({sum(1 for c in report['checks'] if c['status'] == 'ok')}/{len(report['checks'])} ok)")
    return "\n".join(lines)
