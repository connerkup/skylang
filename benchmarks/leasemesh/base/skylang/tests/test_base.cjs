const assert = require("node:assert/strict");
const crypto = require("node:crypto");

const BASE = process.env.TEST_URL || "http://127.0.0.1:3000";
const SECRET = process.env.JWT_SECRET || "test-secret";

function jwt(id, orgId, role) {
  const b64u = (v) => Buffer.from(JSON.stringify(v)).toString("base64url");
  const h = b64u({ alg: "HS256", typ: "JWT" });
  const p = b64u({ id, org_id: orgId, role, exp: Math.floor(Date.now() / 1000) + 300 });
  const sig = crypto.createHmac("sha256", SECRET).update(`${h}.${p}`).digest("base64url");
  return `${h}.${p}.${sig}`;
}

async function main() {
  const org = crypto.randomUUID();
  const admin = crypto.randomUUID();
  const holder = crypto.randomUUID();
  const tokAdmin = { Authorization: `Bearer ${jwt(admin, org, "Admin")}`, "Content-Type": "application/json" };
  const tokHolder = { Authorization: `Bearer ${jwt(holder, org, "Member")}`, "Content-Type": "application/json" };
  const pid = crypto.randomUUID();
  const lid = crypto.randomUUID();

  let r = await fetch(`${BASE}/readyz`);
  assert.equal(r.status, 200);

  r = await fetch(`${BASE}/createpool`, {
    method: "POST",
    headers: tokAdmin,
    body: JSON.stringify({ request_id: crypto.randomUUID(), pool_id: pid, capacity: 100, min_buffer: 10 }),
  });
  assert.equal(r.status, 200);

  r = await fetch(`${BASE}/allocatelease`, {
    method: "POST",
    headers: tokHolder,
    body: JSON.stringify({ request_id: crypto.randomUUID(), lease_id: lid, pool_id: pid, holder_id: holder, units: 50 }),
  });
  assert.equal(r.status, 200);

  r = await fetch(`${BASE}/resizelease`, {
    method: "POST",
    headers: tokHolder,
    body: JSON.stringify({ request_id: crypto.randomUUID(), lease_id: lid, new_units: 70 }),
  });
  assert.equal(r.status, 200);

  r = await fetch(`${BASE}/releaselease`, {
    method: "POST",
    headers: tokHolder,
    body: JSON.stringify({ request_id: crypto.randomUUID(), lease_id: lid }),
  });
  assert.equal(r.status, 200);

  r = await fetch(`${BASE}/getpool?pool_id=${pid}`, { headers: tokAdmin });
  assert.equal(r.status, 200);
  const rows = await r.json();
  assert.equal(rows[0].reserved, 0);
  console.log("PHASE0_SKYLANG_BASE_OK");
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
