"""Tests for multi-contract WorldDiff merge and drop-in Git custom merge driver (#11)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

from skylang.cli import main as cli_main
from skylang.loom.parser import parse_source
from skylang.loom.worlds import (
    MergeVerdict,
    WorldDiffDocument,
    merge_program_worlds,
    three_way_program_document,
)
from skylang.loom.worlds.git_driver import (
    install_git_merge_driver,
    run_git_merge_driver,
)

BASE_SINGLE = """system Vault {
  entity Account {
    id: UUID
    balance: Int
    invariant NonNeg: balance >= 0
    invariant MaxCap: balance <= 1000000
  }
  store Db: Relational<Account>
  contract Deposit(id: UUID, amt: Int) {
    guarantee: Atomic
    onExecute {
      acc = Db.get(Account, id) else reject("MISSING")
      ensure amt > 0 else reject("BAD_AMT")
      ensure amt <= 1000000 - acc.balance else reject("OVER_CAP")
      acc.balance += amt
      Db.save(acc)
    }
  }
}
"""

BASE_MULTI = """system Vault {
  entity Account {
    id: UUID
    balance: Int
    invariant NonNeg: balance >= 0
    invariant MaxCap: balance <= 1000000
  }
  store Db: Relational<Account>
  contract Deposit(id: UUID, amt: Int) {
    guarantee: Atomic
    onExecute {
      acc = Db.get(Account, id) else reject("MISSING")
      ensure amt > 0 else reject("BAD_AMT")
      ensure amt <= 1000000 - acc.balance else reject("OVER_CAP")
      acc.balance += amt
      Db.save(acc)
    }
  }
  contract Withdraw(id: UUID, amt: Int) {
    guarantee: Atomic
    onExecute {
      acc = Db.get(Account, id) else reject("MISSING")
      ensure amt > 0 else reject("BAD_AMT")
      ensure acc.balance >= amt else reject("LOW")
      acc.balance -= amt
      Db.save(acc)
    }
  }
}
"""


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    assert _git(repo, "init", "-b", "main").returncode == 0
    assert _git(repo, "config", "user.name", "SkyLang Test").returncode == 0
    assert _git(repo, "config", "user.email", "test@skylang.dev").returncode == 0


def _commit_all(repo: Path, msg: str) -> None:
    assert _git(repo, "add", "-A").returncode == 0
    res = _git(repo, "commit", "-m", msg)
    assert res.returncode == 0, res.stderr + res.stdout


def test_multi_contract_merge_and_schema_roundtrip(tmp_path: Path, capsys):
    added_ours_contract = """  contract Freeze(id: UUID) {
    guarantee: Atomic
    onExecute {
      acc = Db.get(Account, id) else reject("MISSING")
      acc.balance = 0
      Db.save(acc)
    }
  }
}
"""
    added_theirs_contract = """  contract Bonus(id: UUID) {
    guarantee: Atomic
    onExecute {
      acc = Db.get(Account, id) else reject("MISSING")
      ensure acc.balance <= 999999 else reject("OVER_CAP")
      acc.balance += 1
      Db.save(acc)
    }
  }
}
"""
    ours_multi = BASE_MULTI[:-2] + added_ours_contract
    theirs_multi = BASE_MULTI[:-2] + added_theirs_contract

    pm = merge_program_worlds(
        parse_source(BASE_MULTI),
        parse_source(ours_multi),
        parse_source(theirs_multi),
    )
    assert pm.verdict == MergeVerdict.CLEAN
    assert pm.contract_changes["added_ours"] == ["Freeze"]
    assert pm.contract_changes["added_theirs"] == ["Bonus"]
    doc = three_way_program_document(pm, digests={"base": "a", "ours": "b", "theirs": "c"})
    raw = json.loads(json.dumps(doc.to_dict()))
    assert raw["kind"] == "three_way_program"
    assert WorldDiffDocument.from_dict(raw).to_dict() == raw

    # CLI multi-contract merge without --contract emits three_way_program
    b = tmp_path / "base.lx"
    o = tmp_path / "ours.lx"
    t = tmp_path / "theirs.lx"
    b.write_text(BASE_MULTI, encoding="utf-8")
    o.write_text(ours_multi, encoding="utf-8")
    t.write_text(theirs_multi, encoding="utf-8")
    assert cli_main(["merge", str(b), str(o), str(t)]) == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["kind"] == "three_way_program"
    assert cli_out["verdict"] == "clean"

    # CLI single-contract merge stays backwards-compatible (kind == "three_way")
    b1 = tmp_path / "base1.lx"
    o1 = tmp_path / "ours1.lx"
    t1 = tmp_path / "theirs1.lx"
    b1.write_text(BASE_SINGLE, encoding="utf-8")
    o1.write_text(BASE_SINGLE, encoding="utf-8")
    t1.write_text(BASE_SINGLE, encoding="utf-8")
    assert cli_main(["merge", str(b1), str(o1), str(t1)]) == 0
    cli_single = json.loads(capsys.readouterr().out)
    assert cli_single["kind"] == "three_way"
    assert cli_single["verdict"] == "clean"


def test_git_merge_driver_clean_and_semantic_conflicts(tmp_path: Path):
    # 1. Clean compatible parallel edits to disjoint contracts
    repo_clean = tmp_path / "repo_clean"
    _init_repo(repo_clean)
    spec_path = repo_clean / "vault.lx"
    spec_path.write_text(BASE_MULTI, encoding="utf-8")
    _commit_all(repo_clean, "base")
    install_git_merge_driver(repo_clean)
    _commit_all(repo_clean, "install driver")

    assert _git(repo_clean, "checkout", "-b", "branch-a").returncode == 0
    spec_path.write_text(
        BASE_MULTI.replace(
            'ensure amt <= 1000000 - acc.balance else reject("OVER_CAP")',
            'ensure amt <= 1000000 - acc.balance else reject("OVER_CAP")\n      ensure amt <= 10000 else reject("MAX_DEP")',
        ),
        encoding="utf-8",
    )
    _commit_all(repo_clean, "branch a deposit cap")

    assert _git(repo_clean, "checkout", "main").returncode == 0
    assert _git(repo_clean, "checkout", "-b", "branch-b").returncode == 0
    spec_path.write_text(
        BASE_MULTI.replace(
            'ensure acc.balance >= amt else reject("LOW")',
            'ensure amt <= 500 else reject("MAX_WD")\n      ensure acc.balance >= amt else reject("LOW")',
        ),
        encoding="utf-8",
    )
    _commit_all(repo_clean, "branch b withdraw cap")

    merge_ok = _git(repo_clean, "merge", "--no-edit", "branch-a")
    assert merge_ok.returncode == 0, merge_ok.stderr + merge_ok.stdout
    merged_src = spec_path.read_text(encoding="utf-8")
    assert "MAX_DEP" in merged_src and "MAX_WD" in merged_src
    assert "<<<<<<<" not in merged_src

    # 2. Non-overlapping EXCLUSIVE WorldDiff conflict on same contract
    repo_excl = tmp_path / "repo_excl"
    _init_repo(repo_excl)
    excl_path = repo_excl / "vault.lx"
    excl_base = BASE_SINGLE.replace(
        'ensure amt > 0 else reject("BAD_AMT")\n      ensure amt <= 1000000 - acc.balance else reject("OVER_CAP")',
        'ensure amt > 0 else reject("BAD_AMT")\n'
        '      ensure acc.balance >= 0 else reject("OK_A")\n'
        '      ensure amt <= 1000000 - acc.balance else reject("OVER_CAP")\n'
        '      ensure acc.balance <= 100000 else reject("OK_B")',
    )
    excl_path.write_text(excl_base, encoding="utf-8")
    _commit_all(repo_excl, "base")
    install_git_merge_driver(repo_excl)
    _commit_all(repo_excl, "install driver")

    assert _git(repo_excl, "checkout", "-b", "excl-a").returncode == 0
    excl_path.write_text(
        excl_base.replace(
            'ensure acc.balance >= 0 else reject("OK_A")',
            'ensure amt >= 100 else reject("MIN_100")',
        ),
        encoding="utf-8",
    )
    _commit_all(repo_excl, "require amt >= 100")

    assert _git(repo_excl, "checkout", "main").returncode == 0
    assert _git(repo_excl, "checkout", "-b", "excl-b").returncode == 0
    excl_path.write_text(
        excl_base.replace(
            'ensure acc.balance <= 100000 else reject("OK_B")',
            'ensure amt <= 10 else reject("MAX_10")',
        ),
        encoding="utf-8",
    )
    _commit_all(repo_excl, "require amt <= 10")

    merge_excl = _git(repo_excl, "merge", "--no-edit", "excl-a")
    assert merge_excl.returncode != 0
    excl_text = excl_path.read_text(encoding="utf-8")
    assert "<<<<<<< ours (SkyLang semantic conflict:" in excl_text
    assert "exclusive WorldDiff" in excl_text

    # 3. Non-overlapping cross-contract Z3 invariant break (ClearLedger-Merge pattern)
    repo_z3 = tmp_path / "repo_z3"
    _init_repo(repo_z3)
    z3_path = repo_z3 / "vault.lx"
    z3_path.write_text(BASE_MULTI, encoding="utf-8")
    _commit_all(repo_z3, "base")
    install_git_merge_driver(repo_z3)
    _commit_all(repo_z3, "install driver")

    assert _git(repo_z3, "checkout", "-b", "tighten-inv").returncode == 0
    z3_path.write_text(
        BASE_MULTI.replace(
            "invariant NonNeg: balance >= 0",
            "invariant NonNeg: balance >= 0\n    invariant ReserveFloor: balance >= 100",
        ).replace(
            'ensure acc.balance >= amt else reject("LOW")',
            'ensure acc.balance - amt >= 100 else reject("LOW")',
        ),
        encoding="utf-8",
    )
    _commit_all(repo_z3, "add reserve floor invariant")

    assert _git(repo_z3, "checkout", "main").returncode == 0
    assert _git(repo_z3, "checkout", "-b", "add-drain").returncode == 0
    z3_path.write_text(
        BASE_MULTI[:-2]
        + """  contract Drain(id: UUID, amt: Int) {
    guarantee: Atomic
    onExecute {
      acc = Db.get(Account, id) else reject("MISSING")
      ensure amt > 0 else reject("BAD_AMT")
      ensure acc.balance >= amt else reject("EMPTY")
      acc.balance -= amt
      Db.save(acc)
    }
  }
}
""",
        encoding="utf-8",
    )
    _commit_all(repo_z3, "add Drain contract respecting balance >= 0")

    merge_z3 = _git(repo_z3, "merge", "--no-edit", "tighten-inv")
    assert merge_z3.returncode != 0
    z3_text = z3_path.read_text(encoding="utf-8")
    assert "<<<<<<< ours (SkyLang semantic conflict:" in z3_text
    assert "ReserveFloor" in merge_z3.stderr or "ReserveFloor" in z3_text

    # 4. True textual line conflict
    b_txt = tmp_path / "b.lx"
    o_txt = tmp_path / "o.lx"
    t_txt = tmp_path / "t.lx"
    b_txt.write_text(BASE_SINGLE, encoding="utf-8")
    o_txt.write_text(BASE_SINGLE.replace("amt > 0", "amt > 1"), encoding="utf-8")
    t_txt.write_text(BASE_SINGLE.replace("amt > 0", "amt > 2"), encoding="utf-8")
    res_txt = run_git_merge_driver(b_txt, o_txt, t_txt)
    assert res_txt.exit_code == 1
    assert res_txt.stage == "text_conflict"
    assert "<<<<<<< ours" in o_txt.read_text(encoding="utf-8")


def test_git_merge_driver_install_hook_guard(tmp_path: Path):
    repo = tmp_path / "repo_hook"
    _init_repo(repo)
    (repo / "main.lx").write_text(BASE_SINGLE, encoding="utf-8")
    _commit_all(repo, "init")

    hook_file = repo / ".git" / "hooks" / "pre-merge-commit"
    hook_file.parent.mkdir(parents=True, exist_ok=True)
    hook_file.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")

    with pytest.raises(FileExistsError):
        install_git_merge_driver(repo, install_hook=True)

    rep = install_git_merge_driver(repo, install_hook=True, force=True)
    assert rep["ok"] is True
    assert rep["pre_merge_commit_hook"] == str(hook_file)
    assert "skylang check" in hook_file.read_text(encoding="utf-8")

    # Idempotent reinstall preserves single .gitattributes line
    install_git_merge_driver(repo, install_hook=True)
    lines = [
        ln.strip()
        for ln in (repo / ".gitattributes").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    assert lines.count("*.lx merge=skylang") == 1
