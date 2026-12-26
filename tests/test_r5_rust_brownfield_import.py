"""R5 tests: zero-dependency Rust brownfield importers (`skylang import sql|prisma|express`).

Runs `rust/target/release/skylang(.exe)` under stripped `PATH=""` (zero Python on PATH)
to verify SQL DDL, Prisma schema, and Express route importing, starter `.lx`
constructive E3 verification, build + certificate checks, lift-plan determinism,
and the native `skylang_import` MCP tool.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BIN_EXT = ".exe" if os.name == "nt" else ""
SKYLANG_BIN = ROOT / "rust" / "target" / "release" / f"skylang{BIN_EXT}"
TIMEOUT_S = 30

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


def _run(
    args: list[str],
    *,
    expect_rc: int = 0,
    cwd: Path | None = None,
    stdin_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    proc = subprocess.run(
        [str(SKYLANG_BIN), *args],
        input=stdin_bytes,
        capture_output=True,
        timeout=TIMEOUT_S,
        env=_zero_python_env(),
        cwd=str(cwd) if cwd is not None else None,
    )
    assert proc.returncode == expect_rc, (
        f"rc={proc.returncode} expected={expect_rc}\n"
        f"stdout={proc.stdout.decode('utf-8', errors='replace')}\n"
        f"stderr={proc.stderr.decode('utf-8', errors='replace')}"
    )
    return proc


SQL_ENUM_SRC = """-- Sample PostgreSQL schema
CREATE TYPE account_status AS ENUM ('open', 'frozen', 'closed');
CREATE TABLE accounts (
  id UUID PRIMARY KEY,
  org_id UUID NOT NULL,
  balance BIGINT NOT NULL CHECK (balance >= 0),
  status account_status NOT NULL,
  memo TEXT
);
"""

SQL_TRANSFERS_SRC = """CREATE TABLE transfers (
  id UUID PRIMARY KEY,
  account_id UUID NOT NULL REFERENCES accounts(id),
  amount BIGINT NOT NULL CHECK (amount >= 0),
  CHECK (amount <= 100000)
);
CREATE INDEX idx_transfers_account ON transfers (account_id);
CREATE UNIQUE INDEX uq_accounts_org_status ON accounts (org_id, status);
"""

PRISMA_SRC = """// Sample Prisma schema
enum OrderState {
  Draft
  Paid
  Cancelled
}

model Customer {
  id     String  @id @default(uuid())
  email  String  @unique
  orgId  String
  orders Order[]
}

model Order {
  id         String     @id @default(uuid())
  customerId String
  customer   Customer   @relation(fields: [customerId], references: [id])
  total      Decimal
  score      Float
  metadata   Json?
  state      OrderState
  @@index([customerId, state])
  @@unique([customerId, id])
}
"""

EXPRESS_SRC = """
app.get('/api/v1/orders', requireAuth, async (req, res) => {
  return res.json([]);
});
app.post('/api/v1/orders', requireAuth, async (req, res) => {
  const { customerId, total } = req.body;
  await stripe.charges.create({ amount: total });
  return res.status(201).json({ customerId });
});
router.post('/api/v1/orders/:id/approve', requireAdmin, async (req, res) => {
  return res.json({ ok: true });
});
router.delete('/api/v1/orders/:id', requireAdmin, async (req, res) => {
  return res.status(204).end();
});
"""


@needs_skylang
def test_r5_import_sql_file_and_dir_full_e3_build(tmp_path: Path) -> None:
    sql_dir = tmp_path / "sql"
    sql_dir.mkdir()
    (sql_dir / "01_accounts.sql").write_text(SQL_ENUM_SRC, encoding="utf-8", newline="\n")
    (sql_dir / "02_transfers.sql").write_text(SQL_TRANSFERS_SRC, encoding="utf-8", newline="\n")

    out_lx = tmp_path / "bank.lx"
    plan_json = tmp_path / "plan.json"
    rep = json.loads(
        _run(
            [
                "import",
                "sql",
                str(sql_dir),
                "--name",
                "SqlBank",
                "--out",
                str(out_lx),
                "--plan-out",
                str(plan_json),
                "--json",
            ]
        ).stdout.decode("utf-8")
    )
    assert rep["schema"] == "skylang.lift_plan.v1"
    assert rep["kind"] == "sql"
    assert rep["system_name"] == "SqlBank"
    assert rep["verified_e3"] is True, rep["check_diagnostics"]
    assert out_lx.is_file()
    assert plan_json.is_file()

    lx_text = out_lx.read_text(encoding="utf-8")
    assert "Enum(Open, Frozen, Closed)" in lx_text
    assert "Ref<Account>" in lx_text
    assert "balance >= 0" in lx_text
    assert "unique(orgId, status)" in lx_text
    assert "index(accountId)" in lx_text

    cats = {item["category"] for item in rep["lift_plan"]}
    assert "transition" in cats
    assert "policy" in cats

    # Full zero-Python lifecycle on imported .lx.
    dist = tmp_path / "dist"
    chk = json.loads(_run(["check", str(out_lx), "--no-z3", "--json"]).stdout.decode("utf-8"))
    assert chk["passed"] is True
    bld = json.loads(_run(["build", str(out_lx), "--out", str(dist), "--json"]).stdout.decode("utf-8"))
    assert bld["halted"] is False
    v = json.loads(
        _run(
            [
                "verify-cert",
                str(dist / "proof_cert.json"),
                "--strict-no-oracle",
                "--source",
                str(out_lx),
                "--json",
            ]
        ).stdout.decode("utf-8")
    )
    assert v["ok"] is True

    # Determinism: running twice yields identical lift_plan.
    rep2 = json.loads(
        _run(["import", "sql", str(sql_dir), "--name", "SqlBank", "--json"]).stdout.decode("utf-8")
    )
    assert rep2["lift_plan"] == rep["lift_plan"]
    assert rep2["source_lx"] == rep["source_lx"]


@needs_skylang
def test_r5_import_prisma_schema_and_lift_plan(tmp_path: Path) -> None:
    schema_path = tmp_path / "schema.prisma"
    out_lx = tmp_path / "shop.lx"
    schema_path.write_text(PRISMA_SRC, encoding="utf-8", newline="\n")

    rep = json.loads(
        _run(
            ["import", "prisma", str(schema_path), "--name", "PrismaShop", "--out", str(out_lx), "--json"]
        ).stdout.decode("utf-8")
    )
    assert rep["kind"] == "prisma"
    assert rep["verified_e3"] is True, rep["check_diagnostics"]
    lx_text = out_lx.read_text(encoding="utf-8")
    assert "Ref<Customer>" in lx_text
    assert "Enum(Draft, Paid, Cancelled)" in lx_text
    assert "Optional<Text>" in lx_text
    assert "index(customerId, state)" in lx_text
    assert "unique(customerId, id)" in lx_text
    cats = {item["category"] for item in rep["lift_plan"]}
    assert "type_refinement" in cats
    assert "transition" in cats
    assert "policy" in cats

    chk = json.loads(_run(["check", str(out_lx), "--no-z3", "--json"]).stdout.decode("utf-8"))
    assert chk["passed"] is True


@needs_skylang
def test_r5_import_express_routes_and_fabric_lift_items(tmp_path: Path) -> None:
    routes_path = tmp_path / "routes.ts"
    out_lx = tmp_path / "api.lx"
    routes_path.write_text(EXPRESS_SRC, encoding="utf-8", newline="\n")

    rep = json.loads(
        _run(
            ["import", "express", str(routes_path), "--name", "ExpressApi", "--out", str(out_lx), "--json"]
        ).stdout.decode("utf-8")
    )
    assert rep["kind"] == "express"
    assert rep["verified_e3"] is True, rep["check_diagnostics"]
    assert rep["contracts_imported"] >= 3
    lx_text = out_lx.read_text(encoding="utf-8")
    assert "contract CreateOrder" in lx_text
    assert "contract ApproveOrder" in lx_text
    assert "contract DeleteOrder" in lx_text
    cats = {item["category"] for item in rep["lift_plan"]}
    assert "policy" in cats
    assert "fabric_boundary" in cats
    assert "contract_logic" in cats

    chk = json.loads(_run(["check", str(out_lx), "--no-z3", "--json"]).stdout.decode("utf-8"))
    assert chk["passed"] is True


@needs_skylang
def test_r5_mcp_skylang_import_and_path_confinement(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "schema.sql").write_text(SQL_ENUM_SRC, encoding="utf-8", newline="\n")
    (ws / "schema.prisma").write_text(PRISMA_SRC, encoding="utf-8", newline="\n")
    (ws / "routes.ts").write_text(EXPRESS_SRC, encoding="utf-8", newline="\n")

    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "skylang_import",
                "arguments": {"kind": "sql", "path": "schema.sql", "out_path": "out_sql.lx"},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "skylang_import",
                "arguments": {"kind": "prisma", "path": "schema.prisma"},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "skylang_import",
                "arguments": {"kind": "express", "path": "routes.ts"},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "skylang_import",
                "arguments": {"kind": "sql", "path": "../outside.sql"},
            },
        },
    ]
    ndjson_in = ("\n".join(json.dumps(r) for r in requests) + "\n").encode("utf-8")
    out = _run(["mcp", "--root", str(ws), "--no-z3"], stdin_bytes=ndjson_in).stdout.decode("utf-8")
    by_id = {m["id"]: m for m in (json.loads(line) for line in out.splitlines() if line.strip())}

    assert by_id[2]["result"]["structuredContent"]["verified_e3"] is True
    assert (ws / "out_sql.lx").is_file()
    assert by_id[3]["result"]["structuredContent"]["verified_e3"] is True
    assert by_id[4]["result"]["structuredContent"]["verified_e3"] is True
    assert by_id[5]["result"]["isError"] is True


@needs_skylang
def test_r5_import_project_recursive_and_hardened_patterns(tmp_path: Path) -> None:
    proj = tmp_path / "full_app"
    (proj / "prisma").mkdir(parents=True)
    (proj / "src" / "routes" / "articles").mkdir(parents=True)
    (proj / "src" / "migrations").mkdir(parents=True)

    (proj / "prisma" / "schema.prisma").write_text(
        """model Article {
  id    String   @id @default(uuid())
  title String
  tags  String[]
}
model Tag {
  orgId  String
  slug   String
  @@id([orgId, slug])
}
""",
        encoding="utf-8",
        newline="\n",
    )
    (proj / "src" / "routes" / "articles" / "index.ts").write_text(
        """router.route('/articles/:slug')
  .get(auth.optional, articleController.getOne)
  .patch(auth.required, (req, res) => {
    const { title } = req.body;
    return res.json({ slug: req.params.slug, title });
  })
  .delete(auth.required, articleController.remove);
""",
        encoding="utf-8",
        newline="\n",
    )

    out_lx = tmp_path / "full.lx"
    rep = json.loads(
        _run(["import", "project", str(proj), "--name", "FullApp", "--out", str(out_lx), "--json"]).stdout.decode("utf-8")
    )
    assert rep["kind"] == "project"
    assert rep["verified_e3"] is True, rep["check_diagnostics"]
    assert rep["entities_imported"] == 2
    assert rep["contracts_imported"] >= 2
    lx = out_lx.read_text(encoding="utf-8")
    assert "entity Article" in lx
    assert "tags: Text" in lx
    assert "unique(orgId, slug)" in lx
    assert "contract UpdateArticle" in lx
    assert "contract DeleteArticle" in lx

    # Verify MCP kind="project" also works under root confinement.
    req = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "skylang_import", "arguments": {"kind": "project", "path": "full_app"}},
    }
    out = _run(["mcp", "--root", str(tmp_path), "--no-z3"], stdin_bytes=(json.dumps(req) + "\n").encode("utf-8"))
    msg = json.loads(out.stdout.decode("utf-8").strip())
    assert msg["result"]["structuredContent"]["verified_e3"] is True
    assert msg["result"]["structuredContent"]["entities_imported"] == 2


@needs_skylang
def test_r5_import_sql_dollar_quotes_alter_and_unnamed_index(tmp_path: Path) -> None:
    sql_path = tmp_path / "migrations.sql"
    sql_path.write_text(
        """CREATE FUNCTION gen_id() RETURNS TEXT AS $$
BEGIN
  RETURN 'id';
END;
$$ LANGUAGE plpgsql;

CREATE TABLE wallets (
  id UUID PRIMARY KEY,
  balance BIGINT NOT NULL CHECK (balance >= 0),
  score INTEGER NOT NULL CHECK (score BETWEEN 0 AND 100)
);
CREATE TABLE ledger_entries (
  id UUID PRIMARY KEY,
  wallet_id UUID NOT NULL,
  FOREIGN KEY (wallet_id) REFERENCES wallets(id)
);
CREATE INDEX ON ledger_entries (wallet_id);
CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS uq_wallet_score ON wallets USING btree (id, score);
ALTER TABLE wallets ADD COLUMN memo TEXT;
""",
        encoding="utf-8",
        newline="\n",
    )
    rep = json.loads(_run(["import", "sql", str(sql_path), "--name", "PgHard", "--json"]).stdout.decode("utf-8"))
    assert rep["verified_e3"] is True, rep["check_diagnostics"]
    lx = rep["source_lx"]
    assert "Ref<Wallet>" in lx
    assert "score >= 0 && score <= 100" in lx
    assert "memo: Optional<Text>" in lx
    assert "index(walletId)" in lx
    assert "unique(id, score)" in lx

