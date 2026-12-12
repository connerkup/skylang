#!/usr/bin/env python3
"""SkyLang Laser Forge Showcase (5 Acts, <5s, zero external services)."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from skylang.loom.compile import compile_source  # noqa: E402
from skylang.loom.parser import parse_source  # noqa: E402
from skylang.loom.worlds import compare_contract_worlds, merge_contract_worlds  # noqa: E402


HERE = Path(__file__).resolve().parent


def _sha256_short(data: str | bytes) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()[:12]


def act_1_compile_and_prove() -> dict:
    print("## Act 1: Compile & Prove FulfillmentCore.lx")
    src = (HERE / "FulfillmentCore.lx").read_text(encoding="utf-8")
    result = compile_source(src, source_dir=HERE, run_surfaces=False)
    if result.halted:
        raise RuntimeError(f"FulfillmentCore failed unexpectedly: {result.diagnostics}")
    obligations = result.verify.obligations
    assert all(o.status == "unsat" for o in obligations)
    print(
        f"- Z3 verification: PASS ({len(obligations)} obligations proved unsat-negated; "
        "0 counterexamples)"
    )
    print(
        f"- Emitted targets: {', '.join(sorted(k for k in result.emissions if k in {'sql', 'typescript', 'dispatcher', 'openapi'}))}"
    )
    return result.emissions


def act_2_slop_caught() -> None:
    print("\n## Act 2: Catching Three Classes of AI-Slop Mechanically (Fail-Closed LXV001)")
    src = (HERE / "FulfillmentCore.lx").read_text(encoding="utf-8")

    # 2a. Dropped credit-limit guard in else branch
    dropped_guard = src.replace(
        '} else {\n        ensure total <= (acct.creditLimit - acct.exposure) else reject("OVER_CREDIT_LIMIT")\n      }',
        "}",
    )
    res_a = compile_source(dropped_guard, source_dir=HERE, run_surfaces=False)
    assert res_a.halted
    ce_a = next(o for o in res_a.verify.obligations if o.status == "sat")
    print(
        f"- 2a Dropped credit-limit guard -> HALTED (`{res_a.diagnostics[0]['code']}`, "
        f"obligation `{ce_a.entity}.{ce_a.invariant}`, witness keys={len(ce_a.counterexample)})"
    )

    # 2b. Unguarded Optional.unwrap
    unguarded_opt = src.replace(
        'ensure acct.suspendedAt.isNone else reject("ACCOUNT_SUSPENDED")',
        'let badTs: Timestamp = acct.suspendedAt.unwrap\n      ensure badTs >= 0 else reject("BAD")',
    )
    res_b = compile_source(unguarded_opt, source_dir=HERE, run_surfaces=False)
    assert res_b.halted
    ce_b = next(o for o in res_b.verify.obligations if o.status == "sat")
    print(
        f"- 2b Unguarded Optional.unwrap -> HALTED (`{res_b.diagnostics[0]['code']}`, "
        f"obligation `{ce_b.invariant}`, formula=`{ce_b.formula}`)"
    )

    # 2c. Unbounded line price inside bounded loop -> fixed-point overflow
    unbounded_loop = src.replace(
        'ensure line.unitPrice >= 0.00 && line.unitPrice <= 100000.00 else reject("INVALID_LINE_PRICE")',
        'ensure line.unitPrice >= 0.00 else reject("INVALID_LINE_PRICE")',
    )
    res_c = compile_source(unbounded_loop, source_dir=HERE, run_surfaces=False)
    assert res_c.halted
    ce_c = next(o for o in res_c.verify.obligations if o.status == "sat")
    print(
        f"- 2c Unbounded loop arithmetic -> HALTED (`{res_c.diagnostics[0]['code']}`, "
        f"obligation `{ce_c.invariant}`, formula=`{ce_c.formula}`)"
    )


def act_3_worlddiff_merge() -> None:
    print("\n## Act 3: WorldDiff Catches Silent Git Merge Bug")
    wd = HERE / "worlddiff"
    base_txt = (wd / "base.lx").read_text(encoding="utf-8")
    ours_txt = (wd / "ours.lx").read_text(encoding="utf-8")
    theirs_txt = (wd / "theirs.lx").read_text(encoding="utf-8")

    git_bin = shutil.which("git")
    if git_bin:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            p_base, p_ours, p_theirs = tdir / "base.lx", tdir / "ours.lx", tdir / "theirs.lx"
            p_base.write_text(base_txt, encoding="utf-8")
            p_ours.write_text(ours_txt, encoding="utf-8")
            p_theirs.write_text(theirs_txt, encoding="utf-8")
            proc = subprocess.run(
                [git_bin, "merge-file", "-p", str(p_ours), str(p_base), str(p_theirs)],
                capture_output=True,
                text=True,
            )
            assert proc.returncode == 0, "expected zero textual git merge conflicts"
            print("- git merge-file -p exit code: 0 (0 textual conflicts!)")

    base_p = parse_source(base_txt)
    ours_p = parse_source(ours_txt)
    theirs_p = parse_source(theirs_txt)
    merge = merge_contract_worlds(
        base_p, ours_p, theirs_p, system="RiskPolicy", contract="AuthorizeCharge"
    )
    compare = compare_contract_worlds(
        ours_p, theirs_p, system="RiskPolicy", contract="AuthorizeCharge"
    )
    assert merge.verdict.value == "exclusive"
    assert compare.relation.value == "disjoint"
    print(f"- WorldDiff 3-way merge verdict: {merge.verdict.value}")
    print(
        f"- WorldDiff pairwise relation (ours vs theirs): {compare.relation.value} "
        f"(witness in {compare.witnesses[0].region}: amount={compare.witnesses[0].assignment.get('param_amount')})"
    )


def act_4_verified_migration() -> str:
    print("\n## Act 4: Verified V1 -> V2 PostgreSQL Schema Migration")
    mig_src = (HERE / "migration.lx").read_text(encoding="utf-8")
    good = compile_source(mig_src, source_dir=HERE, run_surfaces=False)
    assert not good.halted, good.diagnostics
    sql_mig = good.emissions["migrations"]["UpgradeCreditLedger"]
    print("- Safe migration V1 -> V2: PASS (`UpgradeCreditLedger` Z3 obligations unsat)")
    print(f"- Emitted transactional DDL ({len(sql_mig.splitlines())} lines, begins with BEGIN; ends with COMMIT;)")

    unsafe_src = mig_src.replace(
        "a.creditLimit = a.creditLimit + 100.00",
        "a.creditLimit = a.creditLimit + 50.00",
    )
    bad = compile_source(unsafe_src, source_dir=HERE, run_surfaces=False)
    assert bad.halted
    assert bad.emissions == {}
    print(
        f"- Unsafe backfill (+50.00 < min 100.00): HALTED (`{bad.diagnostics[0]['code']}`, "
        "0 SQL statements emitted)"
    )
    return sql_mig


def act_5_artifact_manifest(emissions: dict, mig_sql: str) -> None:
    print("\n## Act 5: Deterministic Artifact Digests")
    openapi_doc = json.loads(emissions["openapi"])
    print(f"- emit_sql.sql: {len(emissions['sql'])} bytes sha256:{_sha256_short(emissions['sql'])}")
    print(f"- emit_typescript.ts: {len(emissions['typescript'])} bytes sha256:{_sha256_short(emissions['typescript'])}")
    print(f"- emit_dispatcher.ts: {len(emissions['dispatcher'])} bytes sha256:{_sha256_short(emissions['dispatcher'])}")
    print(
        f"- emit_openapi.json: {len(emissions['openapi'])} bytes "
        f"(paths={list(openapi_doc['paths'])}) sha256:{_sha256_short(emissions['openapi'])}"
    )
    print(f"- UpgradeCreditLedger.sql: {len(mig_sql)} bytes sha256:{_sha256_short(mig_sql)}")


def main() -> int:
    started = time.perf_counter()
    emissions = act_1_compile_and_prove()
    act_2_slop_caught()
    act_3_worlddiff_merge()
    mig_sql = act_4_verified_migration()
    act_5_artifact_manifest(emissions, mig_sql)
    elapsed = time.perf_counter() - started
    print(f"\nShowcase complete in {elapsed:.2f}s (all 5 acts passed).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
