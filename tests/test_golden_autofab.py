"""Golden autofab — pick/policy/verify harness (no live SDK required)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "examples" / "golden_medusa"
AUTOFAB = ROOT / "tooling" / "golden_autofab.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    return subprocess.run(
        [sys.executable, str(AUTOFAB), *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def test_autofab_policy_priority_and_holds():
    policy = json.loads((GOLDEN / "autofab_policy.json").read_text(encoding="utf-8"))
    assert policy["one_gap_per_loop"] is True
    assert policy["priority"][0] == "reservation_line_link"
    assert "order_module" in policy["hold"]
    assert "cart_surface_area" in policy["hold"]
    assert "money_bignumber" not in policy["hold"]


def test_autofab_pick_writes_prompt_with_rules():
    catalog = json.loads((GOLDEN / "gap_catalog.json").read_text(encoding="utf-8"))
    open_kinds = [
        k
        for k in catalog["required_gap_kinds"]
        if k not in {c["kind"] for c in catalog.get("closed_gaps", [])}
    ]
    assert open_kinds, "need at least one open gap for pick test"
    # Prefer a hold-list gap for pick --gap so we don't depend on priority state
    kind = "soft_delete" if "soft_delete" in open_kinds else open_kinds[0]
    pick_file = GOLDEN / "autofab" / "last_pick.json"
    prompt_file = GOLDEN / "autofab" / "last_prompt.md"
    orig_pick = pick_file.read_text(encoding="utf-8") if pick_file.is_file() else None
    orig_prompt = prompt_file.read_text(encoding="utf-8") if prompt_file.is_file() else None
    try:
        proc = _run("pick", "--gap", kind)
        assert proc.returncode == 0, proc.stderr
        pick = json.loads(pick_file.read_text(encoding="utf-8"))
        assert pick["kind"] == kind
        prompt = prompt_file.read_text(encoding="utf-8")
        assert "ONE gap" in prompt
        assert "No view/surface" in prompt or "No view" in prompt
        assert kind in prompt
    finally:
        if orig_pick is not None:
            pick_file.write_text(orig_pick, encoding="utf-8")
        if orig_prompt is not None:
            prompt_file.write_text(orig_prompt, encoding="utf-8")


def test_autofab_doc_landed():
    text = (ROOT / "docs" / "GOLDEN_AUTOFAB_V0.1.md").read_text(encoding="utf-8")
    assert "**landed**" in text
    assert "Agent.prompt" in text
    assert "one gap" in text.lower()
