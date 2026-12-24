import { Router } from "express";
import { getActor, reqUuid } from "../core/infra";

export const creditRouter = Router();

creditRouter.get("/getfacility", (req, res, next) => {
  try {
    getActor(req);
    reqUuid(req.query.id, "id");
    return res.json([]);
  } catch (err) {
    return next(err);
  }
});

creditRouter.post("/openfacility", (_req, res) => res.status(501).json({ error: "NOT_IMPLEMENTED" }));
creditRouter.post("/drawcredit", (_req, res) => res.status(501).json({ error: "NOT_IMPLEMENTED" }));
creditRouter.post("/revaluehaircut", (_req, res) => res.status(501).json({ error: "NOT_IMPLEMENTED" }));
creditRouter.post("/repaycredit", (_req, res) => res.status(501).json({ error: "NOT_IMPLEMENTED" }));
creditRouter.post("/closefacility", (_req, res) => res.status(501).json({ error: "NOT_IMPLEMENTED" }));
