"""Drive the console through its DOM and confirm settlement against PayoutRail."""

from __future__ import annotations

import json
import random
import subprocess
from pathlib import Path
from queue import Empty, Queue
from threading import Thread

from benchmarks.payoutrail.oracle import DEFAULT_SEED, Client

ROOT = Path(__file__).resolve().parent
TENANTS = [
    {"id": "north", "label": "North", "token": "payout-tenant-1"},
    {"id": "south", "label": "South", "token": "payout-tenant-2"},
]
VENDOR_ROUTE = "#/payouts/new/vendor"
AMOUNT_ROUTE = "#/payouts/new/amount"
CONFIRM_ROUTE = "#/payouts/new/confirm"


class Driver:
    def __init__(self, bundle: Path, backend: str, *, seed: int = DEFAULT_SEED, payout_ids=None):
        self.command = ["node", str(ROOT / "driver.mjs"), str(bundle.resolve())]
        self.backend = backend
        self.seed = seed
        self.config = {"tenants": TENANTS, "payoutIds": payout_ids or {}}
        self.observations = []
        self.replies: Queue = Queue()

    def __enter__(self):
        self.process = subprocess.Popen(
            self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8",
        )
        self.reader = Thread(target=self._read_replies, daemon=True)
        self.reader.start()
        return self

    def _read_replies(self):
        try:
            for line in self.process.stdout:
                self.replies.put(line)
        finally:
            self.replies.put(None)

    def __exit__(self, *_):
        try:
            self.process.stdin.close()
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
        finally:
            self.reader.join(timeout=5)
            self.process.stdout.close()

    def step(self, op: str, *, tab: str = "main", **args) -> dict:
        action = {"op": op, "tab": tab, **args}
        command = action
        if op == "open":
            command = {**action, "backend": self.backend, "seed": str(self.seed), "config": self.config}
        try:
            self.process.stdin.write(json.dumps(command) + "\n")
            self.process.stdin.flush()
            reply = self.replies.get(timeout=30)
        except (BrokenPipeError, Empty) as exc:
            raise AssertionError(f"UIVerify driver failed to answer {action}") from exc
        assert reply is not None, f"UIVerify driver exited during {action}"
        observation = json.loads(reply)
        assert "error" not in observation, (action, observation)
        self.observations.append({"action": action, **observation})
        return observation["snapshot"]


def element(snapshot: dict, testid: str) -> dict:
    matches = [item for item in snapshot["elements"] if item["testid"] == testid]
    assert len(matches) == 1, (testid, snapshot)
    return matches[0]


def check_balance(snapshot: dict, available: int, reserved: int, spent: int) -> None:
    assert [
        element(snapshot, f"balance-{bucket}")["text"] for bucket in ("available", "reserved", "spent")
    ] == [str(available), str(reserved), str(spent)], snapshot


def run_oracle(service, bundle: Path, *, seed: int = DEFAULT_SEED, two_tabs: bool = False) -> dict:
    client = Client(service, seed)
    client.open(1, 500)
    client.open(2, 900)
    cents = random.Random(seed).randint(101, 199)
    fee = (cents + 99) // 100
    with Driver(bundle, service.url, seed=seed) as driver:
        check_balance(driver.step("open"), 500, 0, 0)
        if two_tabs:
            check_balance(driver.step("open", tab="other"), 500, 0, 0)
            assert driver.step("click", tab="other", testid="new-payout")["hash"] == VENDOR_ROUTE
        snapshot = driver.step("type", testid="tenant-switcher", value="south")
        assert element(snapshot, "tenant-switcher")["value"] == "south"
        check_balance(snapshot, 900, 0, 0)

        assert driver.step("click", testid="new-payout")["hash"] == VENDOR_ROUTE
        driver.step("type", testid="vendor", value="0")
        assert driver.step("click", testid="wizard-next")["hash"] == AMOUNT_ROUTE
        driver.step("type", testid="amount", value=str(cents))
        snapshot = driver.step("click", testid="wizard-next")
        assert snapshot["hash"] == CONFIRM_ROUTE
        assert element(snapshot, "confirm-total")["text"] == str(cents + fee)

        snapshot = driver.step("click", testid="confirm-create")
        assert snapshot["hash"] == "#/payouts"
        check_balance(snapshot, 900, 0, 0)
        rows = [item for item in snapshot["elements"] if item["testid"].startswith("payout-row-")]
        assert len(rows) == 1, snapshot
        payout_id = rows[0]["testid"].removeprefix("payout-row-")
        status = f"payout-status-{payout_id}"
        assert element(snapshot, status)["text"] == "Pending"
        snapshot = driver.step("click", testid=f"pay-{payout_id}")
        assert element(snapshot, status)["text"] == "Paid"
        assert any(
            item["testid"] == status and item["text"] == "Paid"
            for mutation in driver.observations[-1]["mutations"]
            for item in mutation["elements"]
        ), driver.observations[-1]
        check_balance(snapshot, 900 - cents - fee, 0, cents + fee)
        assert client.expect(2, "/payouts/read", payoutId=payout_id)["status"] == "Paid"
        assert client.ledger(payout_id) == [(cents, 1, 1)]

        if two_tabs:
            snapshot = driver.step("snapshot", tab="other")
            assert snapshot["hash"] == VENDOR_ROUTE
            assert element(snapshot, "tenant-switcher")["value"] == "north"
            check_balance(snapshot, 500, 0, 0)
            snapshot = driver.step("type", tab="other", testid="tenant-switcher", value="south")
            assert snapshot["hash"] == "#/payouts"
            check_balance(snapshot, 900 - cents - fee, 0, cents + fee)
        return {"seed": seed, "observations": driver.observations}
