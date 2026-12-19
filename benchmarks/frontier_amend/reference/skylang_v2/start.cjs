const path = require("node:path");
const distDir = path.join(__dirname, "dist");
process.chdir(distDir);
require("ts-node").register({ transpileOnly: true, project: "tsconfig.json" });
require(path.join(distDir, "server.ts"));
