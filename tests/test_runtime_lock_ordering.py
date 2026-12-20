"""Regression tests for runtime UUID-sorted row locking on same-table lookups."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from skylang.build import build_project
from skylang.loom.compile import compile_source

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"

TRANSFER_LX = """system RuntimeLockOrder {
  entity Account {
    id: UUID
    balance: Int
    invariant bounds: balance >= 0 && balance <= 10000000
  }
  store Db: Relational<Account>

  contract CreateAccount(requestId: UUID, accountId: UUID, initial: Int) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      ensure initial >= 0 && initial <= 10000000 else reject("BAD_INITIAL")
      acc = Account(id: accountId, balance: initial)
      Db.save(acc)
    }
  }

  contract Transfer(requestId: UUID, fromId: UUID, toId: UUID, amount: Int) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      ensure amount >= 1 && amount <= 1000000 else reject("BAD_AMOUNT")
      ensure fromId != toId else reject("SELF_TRANSFER")
      src = Db.get(Account, fromId) else reject("SRC_NOT_FOUND")
      dst = Db.get(Account, toId) else reject("DST_NOT_FOUND")
      ensure src.balance >= amount else reject("INSUFFICIENT")
      ensure dst.balance <= 10000000 - amount else reject("OVERFLOW")
      src.balance = src.balance - amount
      dst.balance = dst.balance + amount
      Db.save(src, dst)
    }
  }

  query GetAccount(accountId: UUID) -> List<Account, 1> {
    rows = Db.where(Account, row => row.id == accountId, limit: 1)
    return rows
  }
}
"""


def _find_pg_bin(tool: str) -> Path | None:
    found = shutil.which(tool)
    if found:
        return Path(found)
    ext = ".exe" if os.name == "nt" else ""
    for cand_dir in (
        Path(r"C:\Program Files\PostgreSQL\16\bin"),
        Path("/usr/lib/postgresql/16/bin"),
        Path("/opt/homebrew/opt/postgresql@16/bin"),
    ):
        cand = cand_dir / f"{tool}{ext}"
        if cand.is_file():
            return cand
    return None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_emitted_ts_sorts_same_table_locks_at_runtime_and_passes_node_memory_runtime():
    res = compile_source(TRANSFER_LX, run_surfaces=False, use_cache=False)
    assert not res.halted, res.diagnostics
    ts = res.emissions["typescript"]
    assert "// Canonical lock order: [accounts(" in ts
    assert "if (String(fromId).toLowerCase() <= String(toId).toLowerCase())" in ts
    assert 'where({ id: fromId }).forUpdate()' in ts
    assert 'where({ id: toId }).forUpdate()' in ts

    # 3+ same-table lookups use the deduplicated Map + .sort() loop
    sweep_lx = TRANSFER_LX.rstrip()[:-1] + """
  contract SweepThree(requestId: UUID, aId: UUID, bId: UUID, cId: UUID, amount: Int) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      ensure amount >= 1 && amount <= 100000 else reject("BAD_AMOUNT")
      ensure aId != bId && bId != cId && aId != cId else reject("DUP_ACCOUNT")
      a = Db.get(Account, aId) else reject("A_NF")
      b = Db.get(Account, bId) else reject("B_NF")
      c = Db.get(Account, cId) else reject("C_NF")
      ensure a.balance >= amount && b.balance >= amount else reject("INSUFFICIENT")
      ensure c.balance <= 10000000 - amount - amount else reject("OVERFLOW")
      a.balance = a.balance - amount
      b.balance = b.balance - amount
      c.balance = c.balance + amount + amount
      Db.save(a, b, c)
    }
  }
}
"""
    sweep_res = compile_source(sweep_lx, run_surfaces=False, use_cache=False)
    assert not sweep_res.halted, sweep_res.diagnostics
    sweep_ts = sweep_res.emissions["typescript"]
    assert "_lockedRows_accounts" in sweep_ts
    assert ".sort()" in sweep_ts

    if shutil.which("npx") is None or not (TSCHECK / "node_modules").is_dir():
        pytest.skip("tooling/tscheck Node dependencies are required")

    workdir = TSCHECK / "generated" / "runtime_lock_order_mem"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    try:
        (workdir / "infrastructure.ts").write_text(
            'export { db, eventQueue, resetMemoryDb, seedTable, dumpTable, sentMessages } from "../../memory_runtime";\n',
            encoding="utf-8",
        )
        (workdir / "typescript.ts").write_text(ts, encoding="utf-8")
        (workdir / "driver.ts").write_text(
            """
import assert from "node:assert/strict";
import { resetMemoryDb, seedTable, dumpTable } from "./infrastructure";
import { transferRouterExecute } from "./typescript";

const A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const B = "11111111-1111-4111-8111-111111111111";
const MISSING = "99999999-9999-4999-8999-999999999999";

async function main() {
  resetMemoryDb();
  seedTable("accounts", [{ id: A, balance: 500 }, { id: B, balance: 500 }]);

  // Reverse UUID order (A > B) still locks B then A and transfers accurately
  const r1 = await transferRouterExecute({
    requestId: "22222222-2222-4222-8222-222222222222",
    fromId: A,
    toId: B,
    amount: 100,
  });
  assert.equal(r1.status, 200);
  const rows = dumpTable("accounts");
  const byId = new Map(rows.map((r: any) => [r.id, r.balance]));
  assert.equal(byId.get(A), 400);
  assert.equal(byId.get(B), 600);

  // Missing first or second key yields 404 with its own reject code
  await assert.rejects(
    () => transferRouterExecute({ requestId: "33333333-3333-4333-8333-333333333333", fromId: MISSING, toId: B, amount: 10 }),
    (err: any) => err.status === 404 && err.code === "SRC_NOT_FOUND",
  );
  await assert.rejects(
    () => transferRouterExecute({ requestId: "44444444-4444-4444-8444-444444444444", fromId: A, toId: MISSING, amount: 10 }),
    (err: any) => err.status === 404 && err.code === "DST_NOT_FOUND",
  );
  console.log(JSON.stringify({ ok: true }));
}

main().catch((e) => { console.error(e); process.exit(1); });
""",
            encoding="utf-8",
        )
        npx_bin = shutil.which("npx") or "npx"
        proc = subprocess.run(
            [npx_bin, "ts-node", "--transpile-only", "driver.ts"],
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert json.loads(proc.stdout.strip().splitlines()[-1]) == {"ok": True}
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def test_bidirectional_concurrent_transfers_pg16_zero_deadlocks(tmp_path: Path):
    service_url = os.environ.get("LX_DATABASE_URL")
    initdb = _find_pg_bin("initdb") if not service_url else None
    pg_ctl = _find_pg_bin("pg_ctl") if not service_url else None
    psql = _find_pg_bin("psql")
    node_bin = shutil.which("node")
    ts_node_bin = TSCHECK / "node_modules" / "ts-node" / "dist" / "bin.js"
    has_clients = psql and node_bin and ts_node_bin.is_file() and (TSCHECK / "node_modules" / "pg").is_dir()
    if service_url:
        assert has_clients
    elif not (has_clients and initdb and pg_ctl):
        pytest.skip("PostgreSQL 16 binaries and tooling/tscheck dependencies are required")

    proj = tmp_path / "lock_proj"
    proj.mkdir()
    (proj / "main.lx").write_text(TRANSFER_LX, encoding="utf-8")
    out_dir = tmp_path / "dist_out"
    bres = build_project(proj, out_dir, use_cache=False)
    assert not bres.halted, bres.diagnostics

    nm = out_dir / "node_modules"
    nm.symlink_to((TSCHECK / "node_modules").resolve(), target_is_directory=True)

    cluster_dir = tmp_path / "pg"
    data_dir = cluster_dir / "data"
    started = False
    created = False
    iso_db = f"locktest_{uuid.uuid4().hex}"
    admin_url = service_url
    srv_proc: subprocess.Popen[str] | None = None
    try:
        if not admin_url:
            pg_port = _free_port()
            cluster_dir.mkdir()
            log_file = cluster_dir / "pg.log"
            assert subprocess.run(
                [str(initdb), "-D", str(data_dir), "-U", "lx", "-A", "trust", "--encoding=UTF8", "--no-locale"],
                capture_output=True, text=True, check=False,
            ).returncode == 0
            opts = f"-p {pg_port} -h 127.0.0.1" + ("" if os.name == "nt" else " -k ''")
            assert subprocess.run(
                [str(pg_ctl), "-D", str(data_dir), "-l", str(log_file), "-o", opts, "-w", "start"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, check=False,
            ).returncode == 0
            started = True
            admin_url = f"postgresql://lx@127.0.0.1:{pg_port}/postgres"
        assert subprocess.run(
            [str(psql), "-X", "-v", "ON_ERROR_STOP=1", "-d", admin_url, "-c", f"CREATE DATABASE {iso_db};"],
            capture_output=True, text=True, check=False,
        ).returncode == 0
        created = True
        db_url = urlsplit(admin_url)._replace(path=f"/{iso_db}").geturl()

        port = _free_port()
        env = {**os.environ, "PORT": str(port), "DATABASE_URL": db_url, "JWT_SECRET": "lock-secret"}
        srv_proc = subprocess.Popen(
            [node_bin, str(ts_node_bin), "--transpile-only", "--project", "tsconfig.json", "server.ts"],
            cwd=out_dir, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        base_url = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            assert srv_proc.poll() is None, f"server exited early: {srv_proc.communicate()}"
            try:
                with urllib.request.urlopen(f"{base_url}/readyz", timeout=1.0) as r:
                    if r.status == 200:
                        break
            except (urllib.error.URLError, OSError):
                time.sleep(0.2)

        def post(path: str, payload: dict) -> int:
            req = urllib.request.Request(
                f"{base_url}{path}",
                data=json.dumps(payload).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(req, timeout=20.0) as resp:
                    return resp.status
            except urllib.error.HTTPError as exc:
                return exc.code

        def get_bal(aid: str) -> int:
            with urllib.request.urlopen(f"{base_url}/getaccount?accountId={aid}", timeout=10.0) as resp:
                return int(json.loads(resp.read().decode("utf-8"))[0]["balance"])

        acc_a = str(uuid.uuid4())
        acc_b = str(uuid.uuid4())
        assert post("/createaccount", {"requestId": str(uuid.uuid4()), "accountId": acc_a, "initial": 10000}) == 200
        assert post("/createaccount", {"requestId": str(uuid.uuid4()), "accountId": acc_b, "initial": 10000}) == 200

        # 12-thread opposite-direction concurrent transfer burst: 6x A->B and 6x B->A
        barrier = threading.Barrier(12)
        tasks = [
            (acc_a, acc_b, 100) if i < 6 else (acc_b, acc_a, 100)
            for i in range(12)
        ]

        def worker(args: tuple[str, str, int]) -> int:
            src, dst, amt = args
            barrier.wait(timeout=15.0)
            return post("/transfer", {"requestId": str(uuid.uuid4()), "fromId": src, "toId": dst, "amount": amt})

        with ThreadPoolExecutor(max_workers=12) as ex:
            codes = list(ex.map(worker, tasks))

        assert codes == [200] * 12, f"expected 12x 200 with zero deadlocks/500s, got {codes}"
        bal_a = get_bal(acc_a)
        bal_b = get_bal(acc_b)
        assert bal_a == 10000 and bal_b == 10000, f"expected conservation 10000/10000 got {bal_a}/{bal_b}"
    finally:
        if srv_proc is not None:
            srv_proc.terminate()
            try:
                srv_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                srv_proc.kill()
                srv_proc.wait(timeout=5)
        if nm.is_symlink():
            nm.unlink()
        if created and admin_url:
            subprocess.run([str(psql), "-X", "-d", admin_url, "-c", f"DROP DATABASE IF EXISTS {iso_db};"], capture_output=True, check=False)
        if started:
            subprocess.run([str(pg_ctl), "-D", str(data_dir), "-m", "fast", "stop"], capture_output=True, check=False)


def test_string_pk_case_sensitivity_prelookup_order_and_aliased_mutation_rejection():
    if shutil.which("npx") is None or not (TSCHECK / "node_modules").is_dir():
        pytest.skip("tooling/tscheck Node dependencies are required")

    src = """system LockHardening {
  entity Sku {
    id: String
    stock: Int
    invariant bounds: stock >= 0 && stock <= 10000
  }
  entity Account {
    id: UUID
    balance: Int
    invariant bounds: balance >= 0 && balance <= 10000000
  }
  store Db: Relational<Sku, Account>

  contract Move2(requestId: UUID, aId: String, bId: String, qty: Int) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      ensure qty >= 1 && qty <= 1000 else reject("BAD_QTY")
      a = Db.get(Sku, aId) else reject("A_NF")
      b = Db.get(Sku, bId) else reject("B_NF")
      ensure a.stock >= qty && b.stock <= 10000 - qty else reject("BAD_STOCK")
      a.stock = a.stock - qty
      b.stock = b.stock + qty
      Db.save(a, b)
    }
  }

  contract Move3(requestId: UUID, aId: String, bId: String, cId: String, qty: Int) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      ensure qty >= 1 && qty <= 100 else reject("BAD_QTY")
      a = Db.get(Sku, aId) else reject("A_NF")
      b = Db.get(Sku, bId) else reject("B_NF")
      c = Db.get(Sku, cId) else reject("C_NF")
      ensure a.stock >= qty && b.stock >= qty && c.stock <= 10000 - qty - qty else reject("BAD_STOCK")
      a.stock = a.stock - qty
      b.stock = b.stock - qty
      c.stock = c.stock + qty + qty
      Db.save(a, b, c)
    }
  }

  contract TransferWithGuards(requestId: UUID, fromId: UUID, toId: UUID, amount: Int) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      ensure fromId != toId else reject("SELF_TRANSFER")
      let targetId: UUID = toId
      src = Db.get(Account, fromId) else reject("SRC_NF")
      dst = Db.get(Account, targetId) else reject("DST_NF")
      ensure amount >= 1 && amount <= 1000000 else reject("BAD_AMT")
      ensure src.balance >= amount && dst.balance <= 10000000 - amount else reject("BAD")
      src.balance = src.balance - amount
      dst.balance = dst.balance + amount
      Db.save(src, dst)
    }
  }

  contract TransferUnguarded(requestId: UUID, fromId: UUID, toId: UUID, amount: Int) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      ensure amount >= 1 && amount <= 1000 else reject("BAD_AMT")
      src = Db.get(Account, fromId) else reject("SRC_NF")
      dst = Db.get(Account, toId) else reject("DST_NF")
      ensure src.balance >= amount && dst.balance <= 10000000 - amount else reject("BAD")
      src.balance = src.balance - amount
      dst.balance = dst.balance + amount
      Db.save(src, dst)
    }
  }
}
"""
    res = compile_source(src, run_surfaces=False, use_cache=False)
    assert not res.halted, res.diagnostics
    ts = res.emissions["typescript"]
    assert ".toLowerCase()" not in ts.split("move3RouterExecute")[0].split("move2RouterExecute")[1]
    assert 'ALIASED_ROW_MUTATION' in ts

    workdir = TSCHECK / "generated" / "runtime_lock_hardening"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    try:
        (workdir / "infrastructure.ts").write_text(
            'export { db, eventQueue, resetMemoryDb, seedTable, dumpTable, sentMessages } from "../../memory_runtime";\n',
            encoding="utf-8",
        )
        (workdir / "typescript.ts").write_text(ts, encoding="utf-8")
        (workdir / "driver.ts").write_text(
            """
import assert from "node:assert/strict";
import { resetMemoryDb, seedTable, dumpTable } from "./infrastructure";
import {
  move2RouterExecute,
  move3RouterExecute,
  transferWithGuardsRouterExecute,
  transferUnguardedRouterExecute,
} from "./typescript";

const A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const MISSING = "99999999-9999-4999-8999-999999999999";

async function main() {
  resetMemoryDb();
  seedTable("skus", [
    { id: "SKU_A", stock: 100 },
    { id: "sku_a", stock: 10 },
    { id: "SKU_B", stock: 50 },
    { id: "SKU_C", stock: 20 },
  ]);
  seedTable("accounts", [{ id: A, balance: 500 }]);

  // 1. 2-lookup case-sensitive String PKs must NOT collapse SKU_A and sku_a
  await move2RouterExecute({
    requestId: "11111111-1111-4111-8111-111111111111",
    aId: "SKU_A",
    bId: "sku_a",
    qty: 5,
  });
  let byId = new Map(dumpTable("skus").map((r: any) => [r.id, r.stock]));
  assert.equal(byId.get("SKU_A"), 95);
  assert.equal(byId.get("sku_a"), 15);

  // 2. 3-lookup case-sensitive String PKs must NOT 404 due to lowercasing
  await move3RouterExecute({
    requestId: "22222222-2222-4222-8222-222222222222",
    aId: "SKU_A",
    bId: "SKU_B",
    cId: "SKU_C",
    qty: 10,
  });
  byId = new Map(dumpTable("skus").map((r: any) => [r.id, r.stock]));
  assert.equal(byId.get("SKU_A"), 85);
  assert.equal(byId.get("SKU_B"), 40);
  assert.equal(byId.get("SKU_C"), 40);

  // 3. Pre-lookup ensure runs before DB lock / 404, and let targetId does not TDZ
  await assert.rejects(
    () => transferWithGuardsRouterExecute({
      requestId: "33333333-3333-4333-8333-333333333333",
      fromId: MISSING,
      toId: MISSING,
      amount: 10,
    }),
    (err: any) => err.status === 400 && err.code === "SELF_TRANSFER",
  );

  // 4. Unguarded duplicate mutable row binding fails closed with 409 ALIASED_ROW_MUTATION
  await assert.rejects(
    () => transferUnguardedRouterExecute({
      requestId: "44444444-4444-4444-8444-444444444444",
      fromId: A,
      toId: A,
      amount: 100,
    }),
    (err: any) => err.status === 409 && err.code === "ALIASED_ROW_MUTATION",
  );
  const accs = new Map(dumpTable("accounts").map((r: any) => [r.id, r.balance]));
  assert.equal(accs.get(A), 500);

  console.log(JSON.stringify({ ok: true }));
}

main().catch((e) => { console.error(e); process.exit(1); });
""",
            encoding="utf-8",
        )
        npx_bin = shutil.which("npx") or "npx"
        proc = subprocess.run(
            [npx_bin, "ts-node", "--transpile-only", "driver.ts"],
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert json.loads(proc.stdout.strip().splitlines()[-1]) == {"ok": True}
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
