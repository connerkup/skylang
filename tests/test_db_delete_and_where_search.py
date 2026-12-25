"""Tests for Db.delete and Db.where search/membership predicates (contains, starts_with, in_list)."""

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


_APP = """
system DocsApp {
    default principal Member
    error NOT_FOUND
    error FORBIDDEN

    principal Member {
        id: String
        org_id: String
    }

    entity Doc {
        id: String
        org_id: String
        title: String
        body: Text
        status: Enum(Draft, Published, Archived)
    }

    store Db: Relational<Doc>

    policy doc_tenant on Doc: row.org_id == actor.org_id

    contract DeleteDoc(doc_id: String) {
        guarantee: Atomic
        onExecute {
            d = Db.get(Doc, doc_id) else reject(NOT_FOUND)
            ensure d.org_id == caller.org_id else reject(FORBIDDEN)
            Db.delete(d)
        }
    }

    query SearchDocs(q: String, prefix: String, statuses: List<String, 10>) -> List<Doc, 20> {
        rows = Db.where(
            Doc,
            row => row.org_id == caller.org_id && (contains(row.title, q) || starts_with(row.body, prefix)) && in_list(row.status, statuses),
            limit: 20
        )
        return rows
    }
}
"""


def test_delete_and_where_search_compile_and_typecheck(tmp_path: Path):
    res = compile_source(_APP)
    assert not res.halted, res.diagnostics
    assert res.verify.passed
    ts = res.emissions["typescript"]
    assert '.delete()' in ts
    assert 'ILIKE ?' in ts
    assert 'whereIn' in ts

    spec = tmp_path / "docs.lx"
    spec.write_text(_APP, encoding="utf-8")
    generated = _TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="delete-search-", dir=generated) as work:
        out_dir = Path(work)
        built = build_project(spec, out_dir)
        assert not built.halted, built.diagnostics
        tsc_bin = _TSCHECK / "node_modules" / ".bin" / ("tsc.cmd" if os.name == "nt" else "tsc")
        cmd = [str(tsc_bin), "--noEmit", "-p", str(out_dir / "tsconfig.json")] if tsc_bin.exists() else [
            shutil.which("npx") or "npx.cmd", "tsc", "--noEmit", "-p", str(out_dir / "tsconfig.json")
        ]
        proc = subprocess.run(cmd, cwd=str(_TSCHECK), capture_output=True, text=True)
        assert proc.returncode == 0, proc.stdout + proc.stderr


def test_delete_requires_atomic_guarantee():
    src = """
system NoAtomic {
    error NOT_FOUND
    entity Item { id: String }
    store Db: Relational<Item>
    contract Drop(id: String) {
        onExecute {
            it = Db.get(Item, id) else reject(NOT_FOUND)
            Db.delete(it)
        }
    }
}
"""
    res = compile_source(src)
    assert res.halted
    assert any(d.get("code") == "LXG004" for d in res.diagnostics), res.diagnostics


def test_delete_forbidden_in_guard_lxr006():
    src = """
system GuardDel {
    error NOT_FOUND
    entity Item { id: String }
    store Db: Relational<Item>
    guard Bad(id: String) {
        it = Db.get(Item, id) else reject(NOT_FOUND)
        Db.delete(it)
    }
}
"""
    with pytest.raises(ResolutionError) as exc:
        resolve_program(parse_source(src))
    assert exc.value.code == "LXR006"


def test_delete_forbidden_in_query_lxr005():
    src = """
system QueryDel {
    error NOT_FOUND
    entity Item { id: String }
    store Db: Relational<Item>
    query Bad(id: String) -> Int {
        it = Db.get(Item, id) else reject(NOT_FOUND)
        Db.delete(it)
        return 0
    }
}
"""
    with pytest.raises(ResolutionError) as exc:
        resolve_program(parse_source(src))
    assert exc.value.code == "LXR005"
