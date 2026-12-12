"""Tests for v0.6 PR E: Python-esque Loom surface, pure def helpers, end-to-end ADTs, Map, str, and Duration."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from skylang.loom.compile import compile_source

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"


PYTHONIC_LEDGER = """
system PythonicWallet:
  dof: 1

  entity Wallet:
    id: UUID
    balance: Quantity
    invariant non_neg: balance >= 0

  entity LedgerItem:
    id: UUID
    walletId: ref<Wallet>
    amount: Quantity
    invariant pos_amt: amount > 0
    invariant cap_amt: amount <= 1000000

  store Db: Relational<Wallet, LedgerItem>

  def apply_fee(amt: Quantity, fee: Quantity) -> Quantity:
    return amt - fee

  contract Spend(walletId: UUID, amt: Quantity, fee: Quantity):
    guarantee: Atomic
    w = Db.get(Wallet, walletId) else "NOT_FOUND"
    require amt > 0 and fee >= 0 and amt >= fee else "INVALID_ARGS"
    let net = apply_fee(amt, fee)
    require w.balance >= net else "INSUFFICIENT_FUNDS"
    w.balance -= net

  query SumPending(walletId: UUID) -> Quantity:
    rows = Db.where(LedgerItem, r => r.walletId == walletId, limit: 16)
    let total: Quantity = sum(r.amount for r in rows)
    return total
"""


def test_pythonic_loom_compiles_proves_and_autosaves() -> None:
    res = compile_source(PYTHONIC_LEDGER, run_surfaces=False)
    assert not res.halted, f"expected Pythonic Loom to compile cleanly, got {res.diagnostics}"
    sql = res.emissions["sql"]
    ts = res.emissions["typescript"]
    assert "CREATE TABLE wallets" in sql
    # Auto-save emitted for `w.balance -= net` without explicit Db.save(w)
    assert 'await trx("wallets")' in ts and ".update(" in ts
    # Pure `def apply_fee` inlined cleanly
    assert "(amt - fee)" in ts


def test_recursive_def_rejected_with_lxr005() -> None:
    bad = """
    system BadDef:
      entity X:
        id: UUID
      store Db: Relational<X>
      def loop(n: Int) -> Int:
        return loop(n - 1)
    """
    res = compile_source(bad, run_surfaces=False)
    assert res.halted
    assert any(d["code"] == "LXR005" for d in res.diagnostics)


def test_adt_match_exhaustiveness_z3_and_sql() -> None:
    non_exhaustive = """
    system S {
      type Outcome = | Approved(amount: Quantity) | Declined(reasonCode: Int)
      entity Payment {
        id: UUID
        settled: Quantity
        invariant non_neg: settled >= 0
      }
      store Db: Relational<Payment>
      contract Apply(id: UUID, res: Outcome) {
        guarantee: Atomic
        onExecute {
          let delta = match res {
            Approved(a) => a
          }
          p = Db.get(Payment, id) else reject("MISSING")
          ensure delta >= 0 else reject("BAD")
          ensure p.settled <= 9007199254740991 - delta else reject("OVERFLOW")
          p.settled += delta
          Db.save(p)
        }
      }
    }
    """
    res_ne = compile_source(non_exhaustive, run_surfaces=False)
    assert res_ne.halted
    assert any(d["code"] == "LXS001" for d in res_ne.diagnostics)

    exhaustive = non_exhaustive.replace(
        "Approved(a) => a",
        "Approved(a) => a,\n            Declined(rc) => 0",
    )
    res_ok = compile_source(exhaustive, run_surfaces=False)
    assert not res_ok.halted, res_ok.diagnostics
    ts = res_ok.emissions["typescript"]
    assert "export type Outcome =" in ts
    assert 'case "Approved":' in ts and 'case "Declined":' in ts


def test_map_str_and_duration_helpers_compile_and_typecheck(tmp_path: Path) -> None:
    src = """
    system HelpersSys {
      entity Config {
        id: UUID
        label: String
        ttlMs: Int
        tags: Map<String, Int, 8>
        invariant min_ttl: ttlMs >= 0
      }
      store Db: Relational<Config>
      contract SetConfig(id: UUID, label: String, mins: Int, tags: Map<String, Int, 8>) {
        guarantee: Atomic
        onExecute {
          ensure str.len(label) > 0 else reject("EMPTY_LABEL")
          ensure str.contains(label, "prod") else reject("NOT_PROD")
          ensure mins >= 1 && mins <= 60 else reject("BAD_MINS")
          let ms = Duration.minutes(mins)
          c = Config(id: id, label: label, ttlMs: ms, tags: tags)
          Db.save(c)
        }
      }
    }
    """
    res = compile_source(src, run_surfaces=False)
    assert not res.halted, res.diagnostics
    assert "CHECK (jsonb_typeof(tags) = 'object')" in res.emissions["sql"]
    assert '"maxProperties": 8' in res.emissions["openapi"]
    ts = res.emissions["typescript"]
    assert "Record<string, number>" in ts
    assert ".includes(" in ts and ".length" in ts

    if shutil.which("npx") is not None and (TSCHECK / "node_modules").is_dir():
        workdir = TSCHECK / "generated" / "v06_helpers"
        if workdir.exists():
            shutil.rmtree(workdir)
        workdir.mkdir(parents=True)
        (workdir / "infrastructure.ts").write_text(
            'export { db, eventQueue } from "../../infrastructure";\n',
            encoding="utf-8",
        )
        (workdir / "routers.ts").write_text(ts, encoding="utf-8")
        (workdir / "tsconfig.json").write_text(
            '{"compilerOptions":{"target":"ES2022","module":"commonjs","moduleResolution":"node","strict":false,"noEmit":true,"esModuleInterop":true,"skipLibCheck":true,"types":["node"]},"include":["*.ts"]}\n',
            encoding="utf-8",
        )
        npx_bin = shutil.which("npx") or "npx"
        tsc_res = subprocess.run([npx_bin, "tsc", "-p", "."], cwd=workdir, capture_output=True, text=True, timeout=120)
        assert tsc_res.returncode == 0, tsc_res.stdout + tsc_res.stderr
        shutil.rmtree(workdir)
