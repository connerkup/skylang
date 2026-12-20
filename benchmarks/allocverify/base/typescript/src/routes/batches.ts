import { Router } from "express";
import { HttpError, getActor, reqUuid } from "../core/infra";

export const batchesRouter = Router();

batchesRouter.post("/submitbatch", (req, _res, next) => {
  try {
    getActor(req);
    throw new HttpError(501, "SubmitBatch not implemented");
  } catch (err) {
    return next(err);
  }
});

batchesRouter.post("/completebatch", (req, _res, next) => {
  try {
    getActor(req);
    throw new HttpError(501, "CompleteBatch not implemented");
  } catch (err) {
    return next(err);
  }
});

batchesRouter.post("/preemptbatch", (req, _res, next) => {
  try {
    getActor(req);
    throw new HttpError(501, "PreemptBatch not implemented");
  } catch (err) {
    return next(err);
  }
});

batchesRouter.get("/getbatch", (req, _res, next) => {
  try {
    getActor(req);
    reqUuid(req.query.id, "id");
    throw new HttpError(501, "GetBatch not implemented");
  } catch (err) {
    return next(err);
  }
});
