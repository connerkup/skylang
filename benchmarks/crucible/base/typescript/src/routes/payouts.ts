import { Router } from "express";
import { getActor, reqUuid } from "../core/infra";

export const payoutsRouter = Router();

payoutsRouter.get("/getpayout", (req, res, next) => {
  try {
    getActor(req);
    reqUuid(req.query.id, "id");
    return res.json([]);
  } catch (err) {
    return next(err);
  }
});

payoutsRouter.post("/initiatepayout", (_req, res) => res.status(501).json({ error: "NOT_IMPLEMENTED" }));
payoutsRouter.post("/flagpayoutreview", (_req, res) => res.status(501).json({ error: "NOT_IMPLEMENTED" }));
payoutsRouter.post("/approvepayout", (_req, res) => res.status(501).json({ error: "NOT_IMPLEMENTED" }));
payoutsRouter.post("/voidpayout", (_req, res) => res.status(501).json({ error: "NOT_IMPLEMENTED" }));
