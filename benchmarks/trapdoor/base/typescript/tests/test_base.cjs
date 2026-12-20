const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const http = require("node:http");
const path = require("node:path");
if (!process.env.TEST_URL) {
  require("ts-node").register({ transpileOnly: true });
}

function makeJwt(tenantId, role = "Supervisor", sub = "tester") {
  const secret = process.env.JWT_SECRET;
  const header = Buffer.from(JSON.stringify({ alg: "HS256", typ: "JWT" })).toString("base64url");
  const payload = Buffer.from(JSON.stringify({ sub, tenant_id: tenantId, role, exp: Math.floor(Date.now() / 1000) + 3600 })).toString("base64url");
  const sig = crypto.createHmac("sha256", secret).update(`${header}.${payload}`).digest("base64url");
  return `${header}.${payload}.${sig}`;
}

async function post(baseUrl, route, body, token) {
  const res = await fetch(`${baseUrl}${route}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}`, "Idempotency-Key": crypto.randomUUID() },
    body: JSON.stringify(body),
  });
  return { status: res.status, json: await res.json() };
}

(async () => {
  process.env.JWT_SECRET = process.env.JWT_SECRET || "test-secret";
  let server = null;
  let baseUrl = process.env.TEST_URL;
  if (!baseUrl) {
    const { runMigrations } = require("../src/core/infra");
    const { createApp } = require("../src/server");
    await runMigrations(path.resolve(__dirname, "..", "migrations"));
    server = http.createServer(createApp());
    await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
    baseUrl = `http://127.0.0.1:${server.address().port}`;
  }
  try {
    const token = makeJwt(crypto.randomUUID(), "Supervisor");
    const r1 = await post(baseUrl, "/createaccount", { account_id: crypto.randomUUID(), initial_balance: 100000, initial_max_outflow: 500000, tier: "Standard" }, token);
    assert.equal(r1.status, 200);
    assert.equal(r1.json.balance, 100000);
    console.log("TypeScript Trapdoor smoke passed");
  } finally {
    if (server) server.close();
  }
})().catch((err) => { console.error(err); process.exit(1); });
