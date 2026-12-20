import { Router } from "express";
import { HttpError, getActor, reqUuid } from "../core/infra";

export const reservationsRouter = Router();

reservationsRouter.post("/bookslot", (req, _res, next) => {
  try {
    getActor(req);
    throw new HttpError(501, "BookSlot not implemented");
  } catch (err) {
    return next(err);
  }
});

reservationsRouter.post("/rescheduleslot", (req, _res, next) => {
  try {
    getActor(req);
    throw new HttpError(501, "RescheduleSlot not implemented");
  } catch (err) {
    return next(err);
  }
});

reservationsRouter.post("/releaseslot", (req, _res, next) => {
  try {
    getActor(req);
    throw new HttpError(501, "ReleaseSlot not implemented");
  } catch (err) {
    return next(err);
  }
});

reservationsRouter.post("/cancelslot", (req, _res, next) => {
  try {
    getActor(req);
    throw new HttpError(501, "CancelSlot not implemented");
  } catch (err) {
    return next(err);
  }
});

reservationsRouter.post("/migrateslot", (req, _res, next) => {
  try {
    getActor(req);
    throw new HttpError(501, "MigrateSlot not implemented");
  } catch (err) {
    return next(err);
  }
});

reservationsRouter.get("/getreservation", (req, _res, next) => {
  try {
    getActor(req);
    reqUuid(req.query.id, "id");
    throw new HttpError(501, "GetReservation not implemented");
  } catch (err) {
    return next(err);
  }
});
