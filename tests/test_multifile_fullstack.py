"""Multi-file full-stack project tests spanning nested entities, policies, queries, fabrics, workflows, and screens."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from skylang.build import build_project
from skylang.project import (
    ProjectError,
    compile_project,
    diff_against_lock,
    write_lockfile,
)

TSCHECK = Path(__file__).resolve().parents[1] / "tooling" / "tscheck"


def _write_multifile_project(root: Path) -> None:
    (root / "domain").mkdir(parents=True, exist_ok=True)
    (root / "api").mkdir(parents=True, exist_ok=True)
    (root / "integrations").mkdir(parents=True, exist_ok=True)
    (root / "ui").mkdir(parents=True, exist_ok=True)

    (root / "main.lx").write_text(
        """import "./domain/entities.lx"
import "./domain/policies.lx"
import "./api/contracts.lx"
import "./api/queries.lx"
import "./integrations/scanner.lx"
import "./ui/console.lx"

system MultiStack {
  store Db: Relational<Workspace, Scan>
}
""",
        encoding="utf-8",
    )

    (root / "domain" / "entities.lx").write_text(
        """system MultiStack {
  principal User {
    id: UUID
    workspace_id: UUID
  }

  entity Workspace {
    id: UUID
    name: String
    credits: Quantity
    invariant non_neg_credits: credits >= 0
  }

  entity Scan {
    id: UUID
    workspace_id: ref<Workspace>
    slug: String
    score: Int
    is_public: Bool
    status: Enum(Draft, Pending, Failed, Done)
    index(workspace_id, score)
    unique(slug) where row.is_public == true
    invariant score_bounds: score >= 0 && score <= 100
  }

  record WorkspaceTotals {
    key: UUID
    count: Int
    sum: Int
  }

  record ScanRow {
    id: UUID
    slug: String
    score: Int
  }
}
""",
        encoding="utf-8",
    )

    (root / "domain" / "policies.lx").write_text(
        """system MultiStack {
  policy WsRead on read Workspace: row.id == actor.workspace_id
  policy ScanRead on read Scan: row.workspace_id == actor.workspace_id || row.is_public == true
  policy ScanCreate on create Scan: row.workspace_id == actor.workspace_id
  policy ScanWrite on update Scan: row.workspace_id == actor.workspace_id
}
""",
        encoding="utf-8",
    )

    (root / "api" / "contracts.lx").write_text(
        """system MultiStack {
  contract CreateScan(requester: User, scanId: UUID, slug: String, score: Int) {
    guarantee: Atomic
    onExecute {
      ensure score >= 0 && score <= 100 else reject("BAD_SCORE")
      ws = Db.get(Workspace, requester.workspace_id) else reject("WS_NOT_FOUND")
      scan = Scan(
        id: scanId,
        workspace_id: ws.id,
        slug: slug,
        score: score,
        is_public: false,
        status: Draft
      )
      Db.save(scan)
    }
  }
}
""",
        encoding="utf-8",
    )

    (root / "api" / "queries.lx").write_text(
        """system MultiStack {
  query ListScans(requester: User) -> Page<Scan, 50> ensures result.items.length <= 50 {
    rows = Db.where(Scan, row => row.workspace_id == requester.workspace_id, order_by: [score desc, id asc])
    return rows
  }

  query ActionableScans(requester: User) -> List<Scan, 16> ensures result.length <= 16 {
    rows = Db.where(
      Scan,
      row => row.workspace_id == requester.workspace_id && (row.status == Pending || row.status == Failed),
      limit: 16
    )
    return rows
  }

  query TotalsByWorkspace(requester: User) -> List<WorkspaceTotals, 4> ensures result.length <= 4 {
    groups = Db.group(
      Scan,
      row => row.workspace_id == requester.workspace_id,
      by: row.workspace_id,
      limit: 4,
      count: true,
      sum: row.score
    )
    return groups
  }
}
""",
        encoding="utf-8",
    )

    (root / "integrations" / "scanner.ts").write_text(
        """export async function run_deep_scan(
  workspaceId: string,
  targetUrl: string,
  context?: { idempotencyKey: string },
): Promise<number> {
  void workspaceId;
  void targetUrl;
  void context;
  return 88;
}
""",
        encoding="utf-8",
    )
    (root / "integrations" / "package.json").write_text(
        json.dumps({"name": "multistack-scanner", "version": "1.0.0", "private": True}),
        encoding="utf-8",
    )
    (root / "integrations" / "scanner.lx").write_text(
        """system MultiStack {
  fabric Scanner (typescript) from "./scanner.ts" manifest "./package.json" timeout 5000 {
    effect fn run_deep_scan(workspaceId: UUID, targetUrl: String) -> Int
  }

  workflow DeepScanWorkflow(requester: User, scanId: UUID, targetUrl: String, slug: String) {
    score: call Scanner.run_deep_scan(workspaceId: requester.workspace_id, targetUrl: targetUrl) -> scanScore retries 1 timeout 5000
    created: invoke CreateScan(requester: requester, scanId: scanId, slug: slug, score: scanScore)
  }
}
""",
        encoding="utf-8",
    )

    (root / "ui" / "console.lx").write_text(
        """system MultiStack {
  stitch ConsoleUI {
    SwitchWorkspace(workspace_id: String)
    SyncCredits(credits: Quantity)
    Create(requester: User, scanId: UUID, slug: String, score: Int)
  }

  screen Console via ConsoleUI {
    scope workspace_id
    state workspace_id: String = ""
    scoped state credits: Quantity = 0 mirrors Workspace.credits
    state busy: Bool = false
    state error: String = ""
    collection scans: ScanRow

    on SwitchWorkspace(next_ws) {
      ensure !busy else reject("BUSY")
      workspace_id = next_ws
      credits = 0
      error = ""
    }

    on SyncCredits(next_credits) {
      ensure next_credits >= 0 else reject("BAD_CREDITS")
      credits = next_credits
      error = ""
    }

    on Create(requester, scanId, slug, score) {
      ensure !busy else reject("BUSY")
      ensure score >= 0 && score <= 100 else reject("BAD_SCORE")
      busy = true
      error = ""
      send CreateScan(requester: requester, scanId: scanId, slug: slug, score: score)
    }

    on accept CreateScan() {
      busy = false
      error = ""
    }

    on reject CreateScan(code) {
      busy = false
      error = code
    }
  }
}
""",
        encoding="utf-8",
    )


def test_multifile_fullstack_compiles_builds_locks_and_diffs(tmp_path: Path):
    proj = tmp_path / "multistack"
    _write_multifile_project(proj)

    res, loaded = compile_project(proj, run_surfaces=False, use_cache=False)
    assert not res.halted, (res.diagnostics, res.verify.obligations)
    assert loaded is not None
    assert loaded.origin_file["screen:Console"] == "ui/console.lx"
    assert loaded.origin_file["fabric:Scanner"] == "integrations/scanner.lx"
    assert 'from "./integrations/scanner.ts"' in loaded.canonical_lx
    assert 'manifest "./integrations/package.json"' in loaded.canonical_lx

    out = tmp_path / "dist"
    built = build_project(proj, out, use_cache=False)
    assert not built.halted, built.diagnostics
    assert (out / "fabrics" / "Scanner" / "scanner.ts").is_file()
    assert (out / "fabrics" / "Scanner" / "package.json").is_file()
    assert (out / "screens" / "Console.ts").is_file()
    server_ts = (out / "server.ts").read_text(encoding="utf-8")
    assert 'app.post("/api/workflows/deepScanWorkflow", requirePrincipalMiddleware("requester",' in server_ts

    if shutil.which("npx") and (TSCHECK / "node_modules" / "typescript").is_dir():
        nm_link = out / "node_modules"
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(nm_link), str(TSCHECK / "node_modules")], check=True, capture_output=True)
        else:
            nm_link.symlink_to(TSCHECK / "node_modules", target_is_directory=True)
        npx = shutil.which("npx") or "npx.cmd"
        for cmd in ([npx, "--no-install", "tsc"], [npx, "--no-install", "tsc", "-p", "tsconfig.fabrics.json"]):
            proc = subprocess.run(cmd, cwd=out, capture_output=True, text=True, encoding="utf-8", timeout=60)
            assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr

    lock_path = write_lockfile(proj)
    assert lock_path.is_file()
    diff_rep = diff_against_lock(proj)
    assert diff_rep.has_lock is True
    assert diff_rep.compile_halted is False
    assert diff_rep.migration_safe is True


def test_duplicate_screen_across_modules_raises_lxr001(tmp_path: Path):
    proj = tmp_path / "dup_screen"
    _write_multifile_project(proj)
    (proj / "ui" / "console_dup.lx").write_text(
        """system MultiStack {
  stitch DupUI { Ping() }
  screen Console via DupUI {
    on Ping() {}
  }
}
""",
        encoding="utf-8",
    )
    entry = proj / "main.lx"
    entry.write_text('import "./ui/console_dup.lx"\n' + entry.read_text(encoding="utf-8"), encoding="utf-8")
    res, _ = compile_project(proj, run_surfaces=False, use_cache=False)
    assert res.halted
    assert any(
        d.get("code") == "LXR001"
        and "ui/console.lx" in d.get("message", "")
        and "ui/console_dup.lx" in d.get("message", "")
        for d in res.diagnostics
    ), res.diagnostics
