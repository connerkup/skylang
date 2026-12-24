import express, { Router } from "express";
import { Pool } from "pg";

export function createExtARouter(_pool: Pool, _auth: express.RequestHandler): Router {
  return Router();
}
