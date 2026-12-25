"""Tests for first-class cron triggers and CreateAppOptions (beforeJson / registerRoutes) hooks."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

import pytest

from skylang.build import build_project
from skylang.loom.compile import compile_source
from skylang.loom.parser import parse_source
from skylang.loom.semantics.resolution import ResolutionError, resolve_program


_TSCHECK = Path(__file__).resolve().parent.parent / "tooling" / "tscheck"


_CRON_APP = """
system SchedulerApp {
    default principal Member
    error NOT_FOUND

    principal Member {
        id: String
    }

    entity JobLog {
        id: String
        label: String
    }

    store Db: Relational<JobLog>

    contract RecordTick(id: String, label: String) {
        guarantee: Atomic
        onExecute {
            j = JobLog(id: id, label: label)
            Db.save(j)
        }
    }

    contract MemberOnly() {
        onExecute {
            ensure caller.id != "" else reject(NOT_FOUND)
        }
    }

    workflow SweepWorkflow(id: String, label: String) {
        tick: invoke RecordTick(id: id, label: label)
    }

    cron NightlySweep "0 2 * * *" {
        invoke RecordTick(id: "nightly-1", label: "nightly")
    }

    cron HourlyWorkflow "0 * * * *" {
        workflow SweepWorkflow(id: "hourly-1", label: "hourly")
    }
}
"""


def test_cron_validates_and_builds_with_tsc(tmp_path: Path):
    res = compile_source(_CRON_APP)
    assert not res.halted, res.diagnostics

    spec = tmp_path / "scheduler.lx"
    spec.write_text(_CRON_APP, encoding="utf-8")
    generated = _TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="cron-hooks-", dir=generated) as work:
        out_dir = Path(work)
        built = build_project(spec, out_dir)
        assert not built.halted, built.diagnostics
        server_ts = (out_dir / "server.ts").read_text(encoding="utf-8")
        assert "export interface CreateAppOptions" in server_ts
        assert "opts?.beforeJson?.(app);" in server_ts
        assert "opts?.registerRoutes?.(app, { db, jwtSecret: getSecret });" in server_ts
        assert "CRON_JOBS" in server_ts
        assert 'app.post("/api/cron/:name"' in server_ts
        assert "timingSafeEqual" in server_ts
        tsc_bin = _TSCHECK / "node_modules" / ".bin" / ("tsc.cmd" if os.name == "nt" else "tsc")
        cmd = [str(tsc_bin), "--noEmit", "-p", str(out_dir / "tsconfig.json")] if tsc_bin.exists() else [
            shutil.which("npx") or "npx.cmd", "tsc", "--noEmit", "-p", str(out_dir / "tsconfig.json")
        ]
        proc = subprocess.run(cmd, cwd=str(_TSCHECK), capture_output=True, text=True)
        assert proc.returncode == 0, proc.stdout + proc.stderr


def test_cron_rejects_invalid_schedule_lxr008():
    src = """
system BadCron {
    contract Noop() { onExecute { ensure 1 == 1 else reject("E") } }
    cron Bad "not a cron" { invoke Noop() }
}
"""
    with pytest.raises(ResolutionError) as exc:
        resolve_program(parse_source(src))
    assert exc.value.code == "LXR008"


def test_cron_rejects_principal_gated_target_lxr008():
    src = """
system AuthCron {
    default principal User
    principal User { id: String }
    contract Secret() { onExecute { ensure caller.id != "" else reject("E") } }
    cron Bad "0 * * * *" { invoke Secret() }
}
"""
    with pytest.raises(ResolutionError) as exc:
        resolve_program(parse_source(src))
    assert exc.value.code == "LXR008"


def test_cron_rejects_duplicate_and_unknown_target():
    dup = """
system DupCron {
    contract Noop() { onExecute { ensure 1 == 1 else reject("E") } }
    cron A "0 * * * *" { invoke Noop() }
    cron A "5 * * * *" { invoke Noop() }
}
"""
    with pytest.raises(ResolutionError) as exc1:
        resolve_program(parse_source(dup))
    assert exc1.value.code == "LXR001"

    missing = """
system MissingCron {
    cron A "0 * * * *" { invoke Ghost() }
}
"""
    with pytest.raises(ResolutionError) as exc2:
        resolve_program(parse_source(missing))
    assert exc2.value.code == "LXR002"


def test_cron_rejects_arg_mismatch_lxr008():
    src = """
system ArgCron {
    contract Take(x: String) { onExecute { ensure x != "" else reject("E") } }
    cron A "0 * * * *" { invoke Take() }
}
"""
    with pytest.raises(ResolutionError) as exc:
        resolve_program(parse_source(src))
    assert exc.value.code == "LXR008"
