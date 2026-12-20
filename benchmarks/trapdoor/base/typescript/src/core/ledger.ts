import { Express } from "express";
import { PoolClient } from "pg";
import { getPool, HttpError, registerGet, registerPost, reqBodyObject, reqInt, requireAuth, reqUuid, withIdempotentTx } from "./infra";

const VALID_STATUSES = new Set(["Active", "Restricted", "Frozen"]);
const VALID_TIERS = new Set(["Standard", "Growth", "Enterprise"]);

async function loadRow(client: PoolClient, table: string, id: string, tenantId: string): Promise<Record<string, any>> {
  const res = await client.query(`SELECT * FROM ${table} WHERE id = $1 FOR UPDATE`, [id]);
  if (res.rows.length === 0) throw new HttpError(404, `${table} row not found`);
  const row = res.rows[0] as Record<string, any>;
  if (String(row.tenant_id).toLowerCase() !== tenantId.toLowerCase()) throw new HttpError(403, "cross-tenant access denied");
  return row;
}

export function registerLedgerRoutes(app: Express): void {
  for (const [route, tbl] of [
    ["/getaccount", "accounts"],
    ["/getescrow", "escrows"],
    ["/getbatch", "settlement_batches"],
    ["/getinvoice", "batch_invoices"],
  ] as const) {
    registerGet(app, route, async (req, res) => {
      const actor = requireAuth(req);
      const id = reqUuid(req.query.id, "id");
      const q = await getPool().query(`SELECT * FROM ${tbl} WHERE id = $1 AND tenant_id = $2`, [id, actor.tenant_id]);
      res.status(200).json(q.rows);
    });
  }

  registerPost(app, "/createaccount", async (req, res) => {
    const body = reqBodyObject(req);
    const id = reqUuid(body.account_id, "account_id");
    const initBal = reqInt(body.initial_balance, "initial_balance", 0, 2_000_000_000);
    const initMax = reqInt(body.initial_max_outflow, "initial_max_outflow", 0, 1_000_000_000);
    const tier = String(body.tier || "");
    if (!VALID_TIERS.has(tier)) throw new HttpError(400, "invalid tier");
    await withIdempotentTx(req, res, "/createaccount", body, async (client, actor) => {
      const q = await client.query(
        "INSERT INTO accounts (id, tenant_id, status, tier, balance, escrow_locked, reserve_floor, daily_outflow, max_daily_outflow, override_cap, version) VALUES ($1, $2, 'Active', $3, $4, 0, 0, 0, $5, NULL, 1) RETURNING *",
        [id, actor.tenant_id, tier, initBal, initMax]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/configuregovernance", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const newStatus = String(body.new_status || "");
    const newTier = String(body.new_tier || "");
    if (!VALID_STATUSES.has(newStatus) || !VALID_TIERS.has(newTier)) throw new HttpError(400, "invalid status or tier");
    const newFloor = reqInt(body.new_reserve_floor, "new_reserve_floor", 0, 2_000_000_000);
    const newCap = reqInt(body.new_max_outflow, "new_max_outflow", 0, 1_000_000_000);
    const setOverride = Boolean(body.set_override);
    const clearOverride = Boolean(body.clear_override);
    const overrideVal = reqInt(body.override_value ?? 0, "override_value", 0, 1_000_000_000);
    await withIdempotentTx(req, res, "/configuregovernance", body, async (client, actor) => {
      if (actor.role === "Operator") throw new HttpError(403, "Supervisor or Admin required");
      if (setOverride && clearOverride) throw new HttpError(400, "conflicting override flags");
      const acc = await loadRow(client, "accounts", accountId, actor.tenant_id);
      if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
      if (acc.status === "Restricted" && newStatus === "Active" && actor.role !== "Admin") throw new HttpError(403, "Admin required");
      if (newFloor > acc.balance) throw new HttpError(409, "floor above balance");
      if (newStatus !== "Frozen" && acc.daily_outflow > newCap) throw new HttpError(409, "cap below daily_outflow");
      const nextOverride = setOverride ? overrideVal : clearOverride ? null : acc.override_cap;
      const q = await client.query(
        "UPDATE accounts SET status = $1, tier = $2, reserve_floor = $3, max_daily_outflow = $4, override_cap = $5, version = version + 1 WHERE id = $6 RETURNING *",
        [newStatus, newTier, newFloor, newCap, nextOverride, accountId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/highvolumenetting", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const grossIn = reqInt(body.gross_in, "gross_in", 0, 1_500_000_000);
    const grossOut = reqInt(body.gross_out, "gross_out", 0, 1_500_000_000);
    const applyFx = Boolean(body.apply_fx_surcharge);
    const applyRebate = Boolean(body.apply_rebate);
    const rebateCents = reqInt(body.rebate_cents ?? 0, "rebate_cents", 0, 50_000_000);
    await withIdempotentTx(req, res, "/highvolumenetting", body, async (client, actor) => {
      const acc = await loadRow(client, "accounts", accountId, actor.tenant_id);
      if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
      const fxFee = applyFx ? Math.trunc((grossOut * 150) / 10000) : 0;
      const effRebate = applyRebate ? rebateCents : 0;
      const totalIn = grossIn + effRebate;
      const totalOut = grossOut + fxFee;
      if (grossIn < grossOut) {
        if (acc.status === "Restricted" && actor.role !== "Admin") throw new HttpError(403, "Restricted account");
        if (acc.balance - (grossOut - grossIn) < acc.reserve_floor) throw new HttpError(409, "below reserve floor");
      }
      const q = await client.query(
        "UPDATE accounts SET balance = balance + $1 - $2, version = version + 1 WHERE id = $3 RETURNING *",
        [totalIn, totalOut, accountId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/capturesplitsettlement", async (req, res) => {
    const body = reqBodyObject(req);
    const batchId = reqUuid(body.batch_id, "batch_id");
    const payerId = reqUuid(body.payer_id, "payer_id");
    const priId = reqUuid(body.primary_payee_id, "primary_payee_id");
    const secId = reqUuid(body.secondary_payee_id, "secondary_payee_id");
    const feeId = reqUuid(body.fee_account_id, "fee_account_id");
    const gross = reqInt(body.gross_amount, "gross_amount", 1, 500_000_000);
    const waiveFee = Boolean(body.waive_fee);
    await withIdempotentTx(req, res, "/capturesplitsettlement", body, async (client, actor) => {
      if (payerId === priId) throw new HttpError(400, "payer and primary must differ");
      const payer = await loadRow(client, "accounts", payerId, actor.tenant_id);
      const pri = await loadRow(client, "accounts", priId, actor.tenant_id);
      const sec = await loadRow(client, "accounts", secId, actor.tenant_id);
      const feeAcc = await loadRow(client, "accounts", feeId, actor.tenant_id);
      if ([payer, pri, sec, feeAcc].some((a) => a.status === "Frozen")) throw new HttpError(409, "Frozen account");
      const bps = waiveFee ? 0 : payer.tier === "Standard" ? 275 : payer.tier === "Growth" ? 150 : 50;
      const fee = Math.trunc((gross * bps) / 10000);
      const net = gross - fee;
      const priShare = Math.trunc((net * 2) / 3);
      const secShare = net - priShare;
      if (payer.balance - gross < payer.reserve_floor) throw new HttpError(409, "below reserve floor");
      await client.query("UPDATE accounts SET balance = balance - $1, daily_outflow = daily_outflow + $1, version = version + 1 WHERE id = $2", [gross, payerId]);
      await client.query("UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2", [priShare, priId]);
      await client.query("UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2", [secShare, secId]);
      await client.query("UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2", [fee, feeId]);
      const q = await client.query(
        "INSERT INTO settlement_batches (id, tenant_id, payer_id, primary_payee_id, secondary_payee_id, fee_account_id, tier_bps, gross_amount, fee_captured, primary_share, secondary_share, gross_refunded, fee_refunded, primary_refunded, secondary_refunded, status, version) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,0,0,0,0,'Settled',1) RETURNING *",
        [batchId, actor.tenant_id, payerId, priId, secId, feeId, bps, gross, fee, priShare, secShare]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/refundsplitslice", async (req, res) => {
    const body = reqBodyObject(req);
    const batchId = reqUuid(body.batch_id, "batch_id");
    const refundGross = reqInt(body.refund_gross, "refund_gross", 1, 500_000_000);
    await withIdempotentTx(req, res, "/refundsplitslice", body, async (client, actor) => {
      if (actor.role === "Operator") throw new HttpError(403, "Supervisor or Admin required");
      const batch = await loadRow(client, "settlement_batches", batchId, actor.tenant_id);
      if (refundGross > batch.gross_amount - batch.gross_refunded) throw new HttpError(400, "refund exceeds remaining");
      const payer = await loadRow(client, "accounts", String(batch.payer_id), actor.tenant_id);
      const pri = await loadRow(client, "accounts", String(batch.primary_payee_id), actor.tenant_id);
      const sec = await loadRow(client, "accounts", String(batch.secondary_payee_id), actor.tenant_id);
      const feeAcc = await loadRow(client, "accounts", String(batch.fee_account_id), actor.tenant_id);
      const feeSlice = refundGross;
      const priSlice = 0;
      const secSlice = 0;
      const nextStatus = batch.gross_refunded + refundGross === batch.gross_amount ? "FullyRefunded" : "PartiallyRefunded";
      await client.query("UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2", [refundGross, payer.id]);
      await client.query("UPDATE accounts SET balance = balance - $1, version = version + 1 WHERE id = $2", [feeSlice, feeAcc.id]);
      const q = await client.query(
        "UPDATE settlement_batches SET gross_refunded = gross_refunded + $1, fee_refunded = fee_refunded + $2, primary_refunded = primary_refunded + $3, secondary_refunded = secondary_refunded + $4, status = $5, version = version + 1 WHERE id = $6 RETURNING *",
        [refundGross, feeSlice, priSlice, secSlice, nextStatus, batchId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/collateralizedhold", async (req, res) => {
    const body = reqBodyObject(req);
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    const accountId = reqUuid(body.account_id, "account_id");
    const depositOffset = reqInt(body.deposit_offset ?? 0, "deposit_offset", 0, 500_000_000);
    const holdAmount = reqInt(body.hold_amount, "hold_amount", 1, 500_000_000);
    const waiveOrig = Boolean(body.waive_origination_fee);
    const expedite = Boolean(body.expedite);
    await withIdempotentTx(req, res, "/collateralizedhold", body, async (client, actor) => {
      const acc = await loadRow(client, "accounts", accountId, actor.tenant_id);
      if (acc.status === "Frozen") throw new HttpError(409, "Frozen");
      const origFee = waiveOrig ? 0 : Math.trunc((holdAmount * 125) / 10000);
      const expFee = expedite ? 25000 : 0;
      const totalCharge = holdAmount + origFee + expFee;
      const netDelta = depositOffset - totalCharge;
      let nextBal = acc.balance + netDelta;
      let nextOut = acc.daily_outflow;
      if (netDelta < 0) {
        const netDebit = -netDelta;
        if (acc.status === "Restricted" && actor.role !== "Admin") throw new HttpError(403, "Restricted");
        if (nextBal < acc.reserve_floor) throw new HttpError(409, "below floor");
        if (actor.role === "Supervisor" && acc.tier !== "Enterprise" && netDebit >= 500000) throw new HttpError(403, "dual control");
        nextOut += netDebit;
      }
      await client.query("UPDATE accounts SET balance = $1, daily_outflow = $2, escrow_locked = escrow_locked + $3, version = version + 1 WHERE id = $4", [nextBal, nextOut, holdAmount, accountId]);
      const q = await client.query("INSERT INTO escrows (id, tenant_id, account_id, amount, status, disputed, version) VALUES ($1,$2,$3,$4,'Held',FALSE,1) RETURNING *", [escrowId, actor.tenant_id, accountId, holdAmount]);
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/opendispute", async (req, res) => {
    const body = reqBodyObject(req);
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    await withIdempotentTx(req, res, "/opendispute", body, async (client, actor) => {
      if (actor.role === "Operator") throw new HttpError(403, "Supervisor or Admin required");
      const esc = await loadRow(client, "escrows", escrowId, actor.tenant_id);
      if (esc.status !== "Held") throw new HttpError(409, "not Held");
      const q = await client.query("UPDATE escrows SET disputed = TRUE, version = version + 1 WHERE id = $1 RETURNING *", [escrowId]);
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/resolvedispute", async (req, res) => {
    const body = reqBodyObject(req);
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    await withIdempotentTx(req, res, "/resolvedispute", body, async (client, actor) => {
      if (actor.role !== "Admin") throw new HttpError(403, "Admin required");
      await loadRow(client, "escrows", escrowId, actor.tenant_id);
      const q = await client.query("UPDATE escrows SET disputed = FALSE, version = version + 1 WHERE id = $1 RETURNING *", [escrowId]);
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/settleescrowwithfee", async (req, res) => {
    const body = reqBodyObject(req);
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    const benId = reqUuid(body.beneficiary_id, "beneficiary_id");
    const payout = reqInt(body.payout_amount, "payout_amount", 0, 1_000_000_000);
    const fee = reqInt(body.settlement_fee ?? 0, "settlement_fee", 0, 200_000);
    await withIdempotentTx(req, res, "/settleescrowwithfee", body, async (client, actor) => {
      if (actor.role === "Operator") throw new HttpError(403, "Supervisor or Admin required");
      const esc = await loadRow(client, "escrows", escrowId, actor.tenant_id);
      if (esc.status !== "Held") throw new HttpError(409, "not Held");
      if (payout > esc.amount) throw new HttpError(400, "payout exceeds escrow");
      const owner = await loadRow(client, "accounts", String(esc.account_id), actor.tenant_id);
      await loadRow(client, "accounts", benId, actor.tenant_id);
      const refund = esc.amount - payout;
      const nextStatus = payout === 0 ? "Refunded" : "Settled";
      await client.query("UPDATE accounts SET balance = balance + $1 - $2, daily_outflow = daily_outflow + $2, escrow_locked = escrow_locked - $3, version = version + 1 WHERE id = $4", [refund, fee, esc.amount, owner.id]);
      await client.query("UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2", [payout, benId]);
      const q = await client.query("UPDATE escrows SET status = $1, version = version + 1 WHERE id = $2 RETURNING *", [nextStatus, escrowId]);
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/settlebatchinvoice", async (req, res) => {
    const body = reqBodyObject(req);
    const invoiceId = reqUuid(body.invoice_id, "invoice_id");
    const payerId = reqUuid(body.payer_id, "payer_id");
    const merchantId = reqUuid(body.merchant_id, "merchant_id");
    const lines = body.lines;
    if (!Array.isArray(lines) || lines.length < 1 || lines.length > 2) throw new HttpError(400, "lines length 1..2");
    await withIdempotentTx(req, res, "/settlebatchinvoice", body, async (client, actor) => {
      const payer = await loadRow(client, "accounts", payerId, actor.tenant_id);
      await loadRow(client, "accounts", merchantId, actor.tenant_id);
      if (payer.status === "Restricted" && actor.role !== "Admin") throw new HttpError(403, "Restricted payer");
      let chargeTotal = 0;
      let creditTotal = 0;
      let taxTotal = 0;
      for (const item of lines as Array<Record<string, unknown>>) {
        const amt = reqInt(item.amount_cents, "amount_cents", 1, 1_200_000_000);
        const disc = reqInt(item.discount_cents ?? 0, "discount_cents", 0, amt);
        const tax = reqInt(item.tax_cents ?? 0, "tax_cents", 0, 100_000_000);
        const net = amt - disc;
        if (item.is_credit_memo) {
          creditTotal += net;
        } else {
          chargeTotal += net;
          taxTotal += tax;
        }
      }
      const grandNet = chargeTotal + taxTotal - creditTotal;
      await client.query("UPDATE accounts SET balance = balance - $1, daily_outflow = daily_outflow + $1, version = version + 1 WHERE id = $2", [grandNet, payerId]);
      await client.query("UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2", [grandNet, merchantId]);
      const q = await client.query(
        "INSERT INTO batch_invoices (id, tenant_id, payer_id, merchant_id, lines, charge_total, credit_total, tax_total, grand_net, version) VALUES ($1,$2,$3,$4,$5::jsonb,$6,$7,$8,$9,1) RETURNING *",
        [invoiceId, actor.tenant_id, payerId, merchantId, JSON.stringify(lines), chargeTotal, creditTotal, taxTotal, grandNet]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });
}
