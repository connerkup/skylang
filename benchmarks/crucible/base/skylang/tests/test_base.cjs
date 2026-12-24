const assert = require("node:assert/strict");
const crypto = require("node:crypto");

const BASE = (process.env.TEST_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const SECRET = process.env.JWT_SECRET || "ci-secret";

function b64u(obj) {
  return Buffer.from(JSON.stringify(obj)).toString("base64url");
}

function makeJwt(sub, tenantId, role) {
  const hdr = b64u({ alg: "HS256", typ: "JWT" });
  const body = b64u({ sub, id: sub, tenant_id: tenantId, role, exp: Math.floor(Date.now() / 1000) + 3600 });
  const sig = crypto.createHmac("sha256", SECRET).update(`${hdr}.${body}`).digest("base64url");
  return `${hdr}.${body}.${sig}`;
}

async function post(path, payload, token) {
  const rid = payload.request_id || crypto.randomUUID();
  const res = await fetch(`${BASE}${path}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
      "Idempotency-Key": rid,
    },
    body: JSON.stringify({ ...payload, request_id: rid }),
  });
  return res;
}

async function getJson(path, token) {
  const res = await fetch(`${BASE}${path}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  assert.equal(res.status, 200, `${path} expected 200 got ${res.status}`);
  return res.json();
}

async function main() {
  const t = crypto.randomUUID();
  const adm = makeJwt(crypto.randomUUID(), t, "Admin");
  const sup = makeJwt(crypto.randomUUID(), t, "Supervisor");
  const op = makeJwt(crypto.randomUUID(), t, "Operator");

  const a1 = crypto.randomUUID();
  const a2 = crypto.randomUUID();
  const feeAcc = crypto.randomUUID();
  const escId = crypto.randomUUID();

  assert.equal((await post("/createaccount", { account_id: a1, initial_balance: 500000, initial_max_outflow: 400000, tier: "Standard" }, adm)).status, 200);
  assert.equal((await post("/createaccount", { account_id: a2, initial_balance: 100000, initial_max_outflow: 400000, tier: "Growth" }, adm)).status, 200);
  assert.equal((await post("/createaccount", { account_id: feeAcc, initial_balance: 0, initial_max_outflow: 100000, tier: "Standard" }, adm)).status, 200);

  assert.equal((await post("/topupaccount", { account_id: a1, amount: 50000 }, op)).status, 200);
  assert.equal((await post("/directtransfer", { from_id: a1, to_id: a2, amount: 10000 }, op)).status, 200);
  assert.equal((await post("/chargefee", { account_id: a1, fee_account_id: feeAcc, base_amount: 100000, fee_bps: 150 }, op)).status, 200);
  assert.equal((await post("/configuregovernance", { account_id: a1, new_status: "Active", new_tier: "Standard", new_reserve_floor: 5000, new_max_outflow: 400000, set_override: false, clear_override: false, override_value: 0 }, sup)).status, 200);

  assert.equal((await post("/lockescrow", { escrow_id: escId, account_id: a1, amount: 20000 }, op)).status, 200);
  assert.equal((await post("/opendispute", { escrow_id: escId }, sup)).status, 200);
  assert.equal((await post("/settleescrow", { escrow_id: escId, beneficiary_id: a2, payout_amount: 12000 }, adm)).status, 200);

  const a3 = crypto.randomUUID();
  assert.equal((await post("/createaccount", { account_id: a3, initial_balance: 1000, initial_max_outflow: 1000, tier: "Standard" }, adm)).status, 200);
  assert.equal((await post("/emergencyfreeze", { account_id: a3 }, sup)).status, 200);

  const rows = await getJson(`/getaccount?id=${a1}`, adm);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].balance, 500000 + 50000 - 10000 - 1500 - 12000);
  const escRows = await getJson(`/getescrow?id=${escId}`, adm);
  assert.equal(escRows.length, 1);
  assert.equal(escRows[0].status, "Settled");

  console.log("test_base.cjs passed");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
