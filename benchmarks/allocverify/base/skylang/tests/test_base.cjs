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
  return fetch(`${BASE}${path}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
      "Idempotency-Key": rid,
    },
    body: JSON.stringify({ ...payload, request_id: rid }),
  });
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
  const lead = makeJwt(crypto.randomUUID(), t, "Lead");
  const sched = makeJwt(crypto.randomUUID(), t, "Scheduler");
  const c1 = crypto.randomUUID();

  assert.equal((await post("/createcluster", {
    cluster_id: c1,
    tier: "Dedicated",
    capacity_gpus: 64,
    power_budget_kw: 400,
    max_ramp_kw: 80,
  }, lead)).status, 200);

  assert.equal((await post("/adjustpower", { cluster_id: c1, delta_kw: 40 }, sched)).status, 200);
  assert.equal((await post("/configurecluster", {
    cluster_id: c1,
    new_tier: "Dedicated",
    new_status: "Online",
    new_capacity_gpus: 48,
    new_power_budget_kw: 300,
    new_max_ramp_kw: 60,
  }, lead)).status, 200);

  const rows = await getJson(`/getcluster?id=${c1}`, sched);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].capacity_gpus, 48);
  assert.equal(rows[0].power_draw_kw, 40);
  assert.equal(rows[0].power_budget_kw, 300);

  console.log("test_base.cjs passed");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
