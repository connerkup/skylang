#!/usr/bin/env node
"use strict";

const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const ext = process.platform === "win32" ? ".exe" : "";

function resolveBinary() {
  if (process.env.SKYLANG_BIN && fs.existsSync(process.env.SKYLANG_BIN)) {
    return process.env.SKYLANG_BIN;
  }
  const repoLocal = path.resolve(
    __dirname,
    "..",
    "..",
    "..",
    "rust",
    "target",
    "release",
    `skylang${ext}`
  );
  if (fs.existsSync(repoLocal)) {
    return repoLocal;
  }
  const cached = path.join(os.homedir(), ".skylang", "bin", `skylang${ext}`);
  if (fs.existsSync(cached)) {
    return cached;
  }
  return `skylang${ext}`;
}

const bin = resolveBinary();
const res = spawnSync(bin, process.argv.slice(2), { stdio: "inherit" });
if (res.error) {
  process.stderr.write(
    `skylang launcher failed to run '${bin}': ${res.error.message}\n` +
      "Set SKYLANG_BIN or install the static skylang binary from GitHub Releases.\n"
  );
  process.exit(127);
}
process.exit(res.status === null ? 1 : res.status);
