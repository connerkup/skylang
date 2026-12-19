const assert = require("node:assert/strict");
const crypto = require("node:crypto");

const BASE = process.env.TEST_URL || "http://127.0.0.1:3000";
const SECRET = process.env.JWT_SECRET || "test-secret";

function jwt(id, tenantId, role) {
  const b64u = (v) => Buffer.from(JSON.stringify(v)).toString("base64url");
  const h = b64u({ alg: "HS256", typ: "JWT" });
  const p = b64u({ id, tenant_id: tenantId, role, exp: Math.floor(Date.now() / 1000) + 300 });
  const sig = crypto.createHmac("sha256", SECRET).update(`${h}.${p}`).digest("base64url");
  return `${h}.${p}.${sig}`;
}

async function main() {
  const tenant = crypto.randomUUID();
  const admin = crypto.randomUUID();
  const headers = { Authorization: `Bearer ${jwt(admin, tenant, "Admin")}`, "Content-Type": "application/json" };
  const accId = crypto.randomUUID();

  let r = await fetch(`${BASE}/readyz`);
  assert.equal(r.status, 200);

  r = await fetch(`${BASE}/createaccount`, {
    method: "POST",
    headers,
    body: JSON.stringify({ request_id: crypto.randomUUID(), account_id: accId, initial_balance: 1000 }),
  });
  assert.equal(r.status, 200);

  r = await fetch(`${BASE}/creditdeposit`, {
    method: "POST",
    headers,
    body: JSON.stringify({ request_id: crypto.randomUUID(), account_id: accId, amount: 500 }),
  });
  assert.equal(r.status, 200);

  r = await fetch(`${BASE}/reversedeposit`, {
    method: "POST",
    headers,
    body: JSON.stringify({ request_id: crypto.randomUUID(), account_id: accId, amount: 200 }),
  });
  assert.equal(r.status, 200);

  r = await fetch(`${BASE}/getaccount?id=${accId}`, { headers });
  assert.equal(r.status, 200);
  const rows = await r.json();
  assert.equal(rows[0].balance, 1300);
  console.log("SkyLang Phase 0 smoke passed");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
