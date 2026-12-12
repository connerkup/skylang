#!/usr/bin/env node
/**
 * Detect transaction-scoped mutators in TypeScript/JavaScript via the
 * TypeScript compiler API (reuses tooling/tscheck/node_modules).
 *
 * A candidate is a function containing at least one durable write inside an
 * explicit transaction boundary (knex.transaction, prisma.$transaction,
 * dataSource.transaction, sequelize.transaction, queryRunner.startTransaction).
 * Records are shape-only: no source text is emitted.
 */

import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(
  path.join(__dirname, "../tscheck/package.json")
);
const ts = require("typescript");

const WRITE_METHODS = new Set([
  "save",
  "create",
  "update",
  "delete",
  "remove",
  "insert",
  "upsert",
  "createMany",
  "updateMany",
  "deleteMany",
  "bulkCreate",
  "bulkUpdate",
  "bulkDelete",
  "add",
  "set",
  "execute",
  "query",
]);

const TXN_METHODS = new Set([
  "transaction",
  "$transaction",
  "startTransaction",
  "beginTransaction",
]);

const TXN_DECORATORS = new Set(["Transactional", "Transaction"]);

function hasTxnDecorator(node) {
  const mods = node.modifiers || [];
  for (const mod of mods) {
    if (!ts.isDecorator(mod)) continue;
    const expr = mod.expression;
    const name = callName(ts.isCallExpression(expr) ? expr.expression : expr);
    if (name && TXN_DECORATORS.has(name)) return true;
  }
  return false;
}

function sha1(s) {
  return crypto.createHash("sha1").update(s).digest("hex").slice(0, 16);
}

function callName(node) {
  if (!node) return null;
  if (ts.isIdentifier(node)) return node.text;
  if (ts.isPropertyAccessExpression(node)) return node.name.text;
  return null;
}

function dotted(node) {
  if (!node) return "";
  if (ts.isIdentifier(node)) return node.text;
  if (ts.isPropertyAccessExpression(node))
    return `${dotted(node.expression)}.${node.name.text}`;
  if (ts.isCallExpression(node)) return dotted(node.expression);
  return "";
}

function isTxnCall(node) {
  if (!ts.isCallExpression(node)) return false;
  const d = dotted(node.expression).toLowerCase();
  // IndexedDB / browser storage — not a durable DB transaction.
  if (
    d.includes("idb") ||
    d.includes("indexeddb") ||
    d.includes("objectstore") ||
    d.startsWith("db.transaction") ||
    d.includes(".db.transaction")
  ) {
    return false;
  }
  const name = callName(node.expression);
  if (name && TXN_METHODS.has(name)) {
    // Prefer known ORM/client receivers.
    if (
      d.includes("prisma") ||
      d.includes("knex") ||
      d.includes("sequelize") ||
      d.includes("datasource") ||
      d.includes("queryrunner") ||
      d.includes("entitymanager") ||
      d.includes("manager.transaction") ||
      d.includes("connection.transaction") ||
      d.includes("$transaction") ||
      name === "$transaction" ||
      name === "startTransaction" ||
      name === "beginTransaction"
    ) {
      return true;
    }
    // Generic `.transaction(` with a callback arg is still a candidate.
    return node.arguments.some(
      (arg) => ts.isArrowFunction(arg) || ts.isFunctionExpression(arg)
    );
  }
  return (
    d.includes("$transaction") ||
    d.includes("starttransaction") ||
    d.includes("begintransaction")
  );
}

function collectWrites(node, out) {
  if (!node) return;
  if (ts.isCallExpression(node)) {
    const name = callName(node.expression);
    const d = dotted(node.expression).toLowerCase();
    if (name && WRITE_METHODS.has(name)) {
      // Bare `execute` / `query` / `set` are too broad (command buses, mongoose.set).
      if (name === "execute" || name === "query" || name === "set") {
        if (
          d.includes("queryrunner") ||
          d.includes("entitymanager") ||
          d.includes("knex") ||
          d.includes("prisma") ||
          d.includes("sequelize") ||
          d.includes("repository") ||
          d.includes("manager.") ||
          d.endsWith(".raw")
        ) {
          out.push(name);
        }
      } else {
        out.push(name);
      }
    }
    if (
      name === "query" ||
      name === "execute" ||
      d.endsWith(".raw") ||
      d.endsWith(".query")
    ) {
      const arg0 = node.arguments[0];
      if (arg0 && ts.isStringLiteral(arg0)) {
        const u = arg0.text.trim().toUpperCase();
        if (
          u.startsWith("INSERT") ||
          u.startsWith("UPDATE") ||
          u.startsWith("DELETE")
        ) {
          out.push("raw_dml");
        }
      }
    }
  }
  ts.forEachChild(node, (child) => collectWrites(child, out));
}

function emptyCounts() {
  return {
    if: 0,
    for: 0,
    while: 0,
    try: 0,
    throw: 0,
    await: 0,
    return: 0,
    assign: 0,
    call: 0,
    ternary: 0,
    filter_calls: 0,
    select_for_update: 0,
    bulk_calls: 0,
    raw_sql_hints: 0,
    http_hints: 0,
    time_hints: 0,
    optional_hints: 0,
    string_format: 0,
    emit_hints: 0,
    promise_all: 0,
  };
}

function shapeOf(fnNode) {
  const counts = emptyCounts();
  const callAttrs = new Set();
  function walk(node) {
    if (!node) return;
    switch (node.kind) {
      case ts.SyntaxKind.IfStatement:
        counts.if += 1;
        break;
      case ts.SyntaxKind.ForStatement:
      case ts.SyntaxKind.ForInStatement:
      case ts.SyntaxKind.ForOfStatement:
        counts.for += 1;
        break;
      case ts.SyntaxKind.WhileStatement:
      case ts.SyntaxKind.DoStatement:
        counts.while += 1;
        break;
      case ts.SyntaxKind.TryStatement:
        counts.try += 1;
        break;
      case ts.SyntaxKind.ThrowStatement:
        counts.throw += 1;
        break;
      case ts.SyntaxKind.AwaitExpression:
        counts.await += 1;
        break;
      case ts.SyntaxKind.ReturnStatement:
        counts.return += 1;
        break;
      case ts.SyntaxKind.BinaryExpression:
        if (node.operatorToken?.kind === ts.SyntaxKind.EqualsToken)
          counts.assign += 1;
        break;
      case ts.SyntaxKind.VariableDeclaration:
        if (node.initializer) counts.assign += 1;
        break;
      case ts.SyntaxKind.ConditionalExpression:
        counts.ternary += 1;
        counts.optional_hints += 1;
        break;
      case ts.SyntaxKind.PropertyAccessExpression:
        if (node.questionDotToken) counts.optional_hints += 1;
        break;
      case ts.SyntaxKind.CallExpression: {
        counts.call += 1;
        const name = callName(node.expression);
        if (name) callAttrs.add(name);
        const d = dotted(node.expression).toLowerCase();
        if (
          ["findmany", "find", "where", "filter", "select", "query"].includes(
            (name || "").toLowerCase()
          )
        )
          counts.filter_calls += 1;
        if (
          ["createmany", "updatemany", "deletemany", "bulkcreate"].includes(
            (name || "").toLowerCase()
          )
        )
          counts.bulk_calls += 1;
        if (d.includes("forupdate") || d.includes("setlock"))
          counts.select_for_update += 1;
        if (d.endsWith(".raw") || name === "query" || name === "execute")
          counts.raw_sql_hints += 1;
        if (
          d.includes("fetch(") ||
          d.includes("axios") ||
          d.includes("got(") ||
          d.includes("http.") ||
          d.includes("mail") ||
          d.includes("sqs") ||
          d.includes("publish") ||
          d.includes("emit")
        )
          counts.http_hints += 1;
        if (name === "emit" || name === "publish" || name === "dispatch")
          counts.emit_hints += 1;
        if (d.includes("date.now") || d.includes("new date") || name === "now")
          counts.time_hints += 1;
        if (d.includes("promise.all") || name === "allSettled")
          counts.promise_all += 1;
        if (
          name === "findUnique" ||
          name === "findFirst" ||
          name === "findOne"
        )
          counts.optional_hints += 1;
        break;
      }
      case ts.SyntaxKind.TemplateExpression:
      case ts.SyntaxKind.TemplateLiteralType:
        counts.string_format += 1;
        break;
      default:
        break;
    }
    ts.forEachChild(node, walk);
  }
  walk(fnNode);
  return {
    stmt_counts: counts,
    call_attrs: [...callAttrs].sort().slice(0, 40),
    n_body_stmts: fnNode.body?.statements?.length ?? 0,
  };
}

function enclosingFunction(node) {
  let cur = node;
  while (cur) {
    if (
      ts.isFunctionDeclaration(cur) ||
      ts.isFunctionExpression(cur) ||
      ts.isArrowFunction(cur) ||
      ts.isMethodDeclaration(cur) ||
      ts.isMethodSignature(cur)
    ) {
      return cur;
    }
    cur = cur.parent;
  }
  return null;
}

function functionName(fn, sourceFile) {
  if (fn.name && ts.isIdentifier(fn.name)) return fn.name.text;
  // const foo = async () => ...
  if (fn.parent && ts.isVariableDeclaration(fn.parent) && fn.parent.name) {
    return fn.parent.name.getText(sourceFile);
  }
  if (fn.parent && ts.isPropertyAssignment(fn.parent) && fn.parent.name) {
    return fn.parent.name.getText(sourceFile);
  }
  return "<anonymous>";
}

function detectFile(filePath, meta) {
  const text = fs.readFileSync(filePath, "utf8");
  const kind = filePath.endsWith(".tsx")
    ? ts.ScriptKind.TSX
    : filePath.endsWith(".jsx")
      ? ts.ScriptKind.JSX
      : filePath.endsWith(".js")
        ? ts.ScriptKind.JS
        : ts.ScriptKind.TS;
  const sourceFile = ts.createSourceFile(
    filePath,
    text,
    ts.ScriptTarget.Latest,
    true,
    kind
  );
  const candidates = [];
  const seen = new Set();

  function visit(node) {
    // @Transactional() methods with durable writes
    if (
      (ts.isMethodDeclaration(node) || ts.isFunctionDeclaration(node)) &&
      hasTxnDecorator(node)
    ) {
      const writes = [];
      collectWrites(node, writes);
      if (writes.length > 0) {
        const start = sourceFile.getLineAndCharacterOfPosition(node.getStart());
        const end = sourceFile.getLineAndCharacterOfPosition(node.end);
        const qual = functionName(node, sourceFile);
        const rel = path.relative(meta.root, filePath);
        const id = sha1(`${meta.repo}:${rel}:${qual}:${start.line + 1}`);
        if (!seen.has(id)) {
          seen.add(id);
          candidates.push({
            language: "typescript",
            repo: meta.repo,
            framework: meta.framework,
            domain: meta.domain,
            path: rel,
            qualname: qual,
            lineno: start.line + 1,
            end_lineno: end.line + 1,
            txn_kind: "decorator",
            write_count: writes.length,
            write_methods: [...new Set(writes)].sort(),
            shape: shapeOf(node),
            candidate_id: id,
          });
        }
      }
    }

    if (isTxnCall(node)) {
      // Prefer the callback argument as the mutator body when present.
      let target = null;
      if (ts.isCallExpression(node)) {
        for (const arg of node.arguments) {
          if (
            ts.isArrowFunction(arg) ||
            ts.isFunctionExpression(arg)
          ) {
            target = arg;
            break;
          }
        }
      }
      if (!target) target = enclosingFunction(node);
      if (target) {
        const writes = [];
        collectWrites(target, writes);
        if (writes.length > 0) {
          const start = sourceFile.getLineAndCharacterOfPosition(target.getStart());
          const end = sourceFile.getLineAndCharacterOfPosition(target.end);
          const qual = functionName(target, sourceFile);
          const rel = path.relative(meta.root, filePath);
          const id = sha1(`${meta.repo}:${rel}:${qual}:${start.line + 1}`);
          if (!seen.has(id)) {
            seen.add(id);
            candidates.push({
              language: "typescript",
              repo: meta.repo,
              framework: meta.framework,
              domain: meta.domain,
              path: rel,
              qualname: qual,
              lineno: start.line + 1,
              end_lineno: end.line + 1,
              txn_kind: "call",
              write_count: writes.length,
              write_methods: [...new Set(writes)].sort(),
              shape: shapeOf(target),
              candidate_id: id,
            });
          }
        }
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(sourceFile);
  return candidates;
}

function walkFiles(root) {
  const out = [];
  const skip = new Set([
    ".git",
    "node_modules",
    "dist",
    "build",
    ".next",
    "coverage",
    "vendor",
  ]);
  function rec(dir) {
    let entries;
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      return;
    }
    for (const ent of entries) {
      if (skip.has(ent.name)) continue;
      const full = path.join(dir, ent.name);
      if (ent.isDirectory()) rec(full);
      else if (/\.(ts|tsx|js|jsx)$/.test(ent.name) && !ent.name.endsWith(".d.ts"))
        out.push(full);
    }
  }
  rec(root);
  return out;
}

function detectRepo(root, meta) {
  const files = walkFiles(root);
  const candidates = [];
  let parse_failures = 0;
  for (const file of files) {
    try {
      candidates.push(...detectFile(file, { ...meta, root }));
    } catch (err) {
      parse_failures += 1;
    }
  }
  return {
    repo: meta.repo,
    language: "typescript",
    files_scanned: files.length,
    parse_failures,
    candidates,
  };
}

const root = process.argv[2];
const repo = process.argv[3] || path.basename(root);
const framework = process.argv[4] || "unknown";
const domain = process.argv[5] || "unknown";
if (!root) {
  console.error("usage: detect_ts.mjs <root> [repo] [framework] [domain]");
  process.exit(2);
}
const result = detectRepo(root, { repo, framework, domain });
process.stdout.write(
  JSON.stringify({
    n: result.candidates.length,
    files_scanned: result.files_scanned,
    parse_failures: result.parse_failures,
    candidates: result.candidates,
  })
);
