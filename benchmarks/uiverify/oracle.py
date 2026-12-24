"""Drive the console through its DOM and confirm settlement against PayoutRail."""

from __future__ import annotations

import json
import random
import subprocess
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from queue import Empty, Queue
from tempfile import TemporaryFile
from threading import Thread
from typing import TextIO

from benchmarks.payoutrail.oracle import DEFAULT_SEED, Client

ROOT = Path(__file__).resolve().parent
TENANTS = [
    {"id": "north", "label": "North", "token": "payout-tenant-1"},
    {"id": "south", "label": "South", "token": "payout-tenant-2"},
]
LIST_ROUTE = "#/payouts"
VENDOR_ROUTE = "#/payouts/new/vendor"
AMOUNT_ROUTE = "#/payouts/new/amount"
CONFIRM_ROUTE = "#/payouts/new/confirm"
BUCKETS = ("available", "reserved", "spent")
FUZZ_SEQUENCES = 200
_UNCAUGHT_LOG: ContextVar[TextIO | None] = ContextVar("uncaught_log", default=None)
_UNCAUGHT_PREFIX = "[uiverify uncaught] "


@contextmanager
def collect_uncaught_errors():
    errors: list[str] = []
    with TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as log:
        token = _UNCAUGHT_LOG.set(log)
        try:
            yield errors
        finally:
            _UNCAUGHT_LOG.reset(token)
            log.seek(0)
            errors.extend(json.loads(line[len(_UNCAUGHT_PREFIX):]) for line in log if line.startswith(_UNCAUGHT_PREFIX))


class Driver:
    def __init__(
        self, bundle: Path, backend: str, *, seed: int = DEFAULT_SEED, payout_ids=None,
        tenants=(1, 2), inactive_vendors=(),
    ):
        self.command = ["node", str(ROOT / "driver.mjs"), str(bundle.resolve())]
        self.backend = backend
        self.seed = seed
        self.config = {
            "tenants": [
                {**tenant, "token": f"payout-tenant-{number}"}
                for tenant, number in zip(TENANTS, tenants)
            ],
            "payoutIds": payout_ids or {},
            "inactiveVendors": inactive_vendors,
        }
        self.observation = {}
        self.replies: Queue = Queue()

    def __enter__(self):
        log = _UNCAUGHT_LOG.get()
        command = self.command if log is None else [*self.command, "--report-uncaught"]
        self.process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, encoding="utf-8",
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
        self.observation = observation
        assert not observation["snapshot"]["blank"], f"Blank root after {action}"
        assert all(not state["blank"] for state in observation["mutations"]), f"Blank root during {action}"
        return observation["snapshot"]


def element(snapshot: dict, testid: str) -> dict:
    matches = [item for item in snapshot["elements"] if item["testid"] == testid]
    assert len(matches) == 1, (testid, snapshot)
    return matches[0]


def check_balance(snapshot: dict, available: int, reserved: int, spent: int) -> None:
    assert [
        element(snapshot, f"balance-{bucket}")["text"] for bucket in BUCKETS
    ] == [str(available), str(reserved), str(spent)], snapshot


def check_smoke(client: Client, bundle: Path, seed: int, two_tabs: bool) -> None:
    client.open(1, 500)
    client.open(2, 900)
    cents = random.Random(seed).randint(101, 199)
    fee = (cents + 99) // 100
    with Driver(bundle, client.service.url, seed=seed) as driver:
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
            for mutation in driver.observation["mutations"]
            for item in mutation["elements"]
        ), "No observed Paid transition"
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

def request_log(driver: Driver, path: str) -> list[dict]:
    return [request for request in driver.observation["requests"] if request["path"] == path]


def hooked(snapshot: dict) -> dict:
    return {item["testid"]: item for item in snapshot["elements"]}


def enter_amount(driver: Driver, vendor: int = 0, amount: int = 101) -> dict:
    driver.step("click", testid="new-payout")
    driver.step("type", testid="vendor", value=str(vendor))
    driver.step("click", testid="wizard-next")
    return driver.step("type", testid="amount", value=str(amount))


def new_payout(driver: Driver, vendor: int = 0, amount: int = 101) -> tuple[str, dict]:
    enter_amount(driver, vendor, amount)
    driver.step("click", testid="wizard-next")
    snapshot = driver.step("click", testid="confirm-create")
    creates = request_log(driver, "/payouts/create")
    assert len(creates) == 1 and creates[0]["status"] == 200, "Expected one successful creation"
    return creates[0]["body"]["payoutId"], snapshot


def check_double_submit(client: Client, bundle: Path, seed: int) -> None:
    client.open(3, 500)
    with Driver(bundle, client.service.url, seed=seed, tenants=(3,)) as driver:
        driver.step("open")
        payout_id, _ = new_payout(driver)
        snapshot = driver.step("double-click", testid=f"pay-{payout_id}")
        assert not request_log(driver, "/payouts/create"), "Pay created another payout"
        assert client.ledger(payout_id) == [(101, 1, 1)], "Expected exactly one provider charge"
        assert [key for key in hooked(snapshot) if key.startswith("payout-row-")] == [
            f"payout-row-{payout_id}"
        ], "Expected one payout after the double click"
        assert len(request_log(driver, "/payouts/pay")) == 1, "Rapid double click sent multiple Pay requests"


def check_enabled_actions(client: Client, bundle: Path, seed: int) -> None:
    client.open(4, 500)
    charging, _ = client.create(4, 300)
    client.pay(4, charging, 202, pauseAfterCharge=True)
    fixtures = [charging, client.create(4, 200)[0], client.create(4, 197)[0]]
    with Driver(
        bundle, client.service.url, seed=seed, tenants=(4,),
        payout_ids={"north": fixtures}, inactive_vendors=(3,),
    ) as driver:
        snapshot = driver.step("open")
        check_balance(snapshot, 197, 303, 0)
        for payout_id in fixtures:
            for action in ("pay", "retry", "cancel"):
                testid = f"{action}-{payout_id}"
                control = hooked(snapshot).get(testid)
                if control and not control["disabled"]:
                    snapshot = driver.step("click", testid=testid)
                    for request in driver.observation["requests"]:
                        status = request.get("status", 0)
                        assert not 400 <= status < 500, (
                            f"Enabled {action} was predictably rejected with {request['payload'].get('error')}"
                        )
        driver.step("click", testid="new-payout")
        driver.step("type", testid="vendor", value="3")
        snapshot = driver.step("click", testid="wizard-next")
        assert snapshot["hash"] == VENDOR_ROUTE, "Inactive vendor advanced the wizard"
        driver.step("type", testid="vendor", value="0")
        driver.step("click", testid="wizard-next")
        for invalid in ("0", "-1", "10001"):
            driver.step("type", testid="amount", value=invalid)
            snapshot = driver.step("click", testid="wizard-next")
            assert snapshot["hash"] == AMOUNT_ROUTE, f"Invalid amount {invalid} advanced the wizard"


def check_unhandled_reject(client: Client, bundle: Path, seed: int) -> None:
    client.open(5, 200)
    first, _ = client.create(5, 150)
    second, _ = client.create(5, 100)
    with Driver(bundle, client.service.url, seed=seed, tenants=(5,),
                payout_ids={"north": [first, second]}) as driver:
        main = driver.step("open")
        driver.step("open", tab="other")
        assert not element(main, f"pay-{second}")["disabled"], "Expected Pay to be enabled before the race"
        driver.step("click", testid=f"pay-{second}", hold={"path": "/payouts/pay"})
        driver.step("click", tab="other", testid=f"pay-{first}")
        snapshot = driver.step("release")
        replies = request_log(driver, "/payouts/pay")
        assert [(reply["status"], reply["payload"].get("error")) for reply in replies] == [
            (409, "NO_FUNDS"),
        ], "Expected the other window's payment to cause a NO_FUNDS reject"
        assert element(snapshot, "error")["text"] == "NO_FUNDS", "Reject code missing from the error region"
        assert element(snapshot, f"payout-status-{second}")["text"] == "Pending"
        assert client.ledger(second) == [], "Rejected payment reached the provider"
        check_current(client, 5, snapshot, [first, second])


def check_current(client: Client, tenant: int, snapshot: dict, payout_ids: list[str]) -> None:
    account = client.expect(tenant, "/accounts/read")
    actual = [element(snapshot, f"balance-{bucket}")["text"] for bucket in BUCKETS]
    assert actual == [str(account[bucket]) for bucket in BUCKETS], f"Stale balance {actual}"
    for payout_id in payout_ids:
        row = client.expect(tenant, "/payouts/read", payoutId=payout_id)
        assert element(snapshot, f"payout-status-{payout_id}")["text"] == row["status"], (
            f"Stale payout status for {payout_id}"
        )


def check_stale_state(client: Client, bundle: Path, seed: int) -> None:
    client.open(6, 500)
    with Driver(bundle, client.service.url, seed=seed, tenants=(6,)) as driver:
        driver.step("open")
        ids = []
        for vendor in (0, 2):
            payout_id, snapshot = new_payout(driver, vendor)
            ids.append(payout_id)
            check_current(client, 6, snapshot, ids)
            snapshot = driver.step("click", testid=f"pay-{payout_id}")
            check_current(client, 6, snapshot, ids)


def check_tenant_flash(client: Client, bundle: Path, seed: int) -> None:
    client.open(7, 500)
    client.open(8, 900)
    north, _ = client.create(7, 100)
    charging, _ = client.create(7, 50)
    south, _ = client.create(8, 200)
    client.pay(7, north)
    client.pay(7, charging, 202, pauseAfterCharge=True)
    with Driver(bundle, client.service.url, seed=seed, tenants=(7, 8),
                payout_ids={"north": [north, charging], "south": [south]}) as driver:
        previous = hooked(driver.step("open"))
        driver.step("click", testid="refresh", hold={"path": "/accounts/read", "token": "payout-tenant-7"})
        assert any("status" not in request for request in request_log(driver, "/accounts/read"))
        driver.step("type", testid="tenant-switcher", value="south")
        switched = driver.observation
        snapshot = driver.step("release")
        for observation in (switched, driver.observation):
            for state in [*observation["mutations"], observation["snapshot"]]:
                items = hooked(state)
                for payout_id in (north, charging):
                    assert f"payout-row-{payout_id}" not in items, "Previous tenant's row flashed during switch"
                for bucket in BUCKETS:
                    testid = f"balance-{bucket}"
                    assert items.get(testid, {}).get("text") != previous[testid]["text"], (
                        f"Previous {bucket} balance flashed during switch"
                    )
        assert element(snapshot, "tenant-switcher")["value"] == "south"
        check_current(client, 8, snapshot, [south])


def check_wizard_skip(client: Client, bundle: Path, seed: int) -> None:
    def check_guard(driver: Driver, snapshot: dict, *routes: str) -> None:
        assert snapshot["hash"] in routes, f"Wizard reached {snapshot['hash']} without a valid draft"
        for state in [*driver.observation["mutations"], snapshot]:
            assert "wizard-confirm" not in hooked(state) and "confirm-create" not in hooked(state), (
                "Confirmation rendered without a valid draft"
            )
        assert not request_log(driver, "/payouts/create"), "Invalid wizard navigation submitted a payout"

    client.open(9, 500)
    with Driver(bundle, client.service.url, seed=seed, tenants=(9,)) as driver:
        driver.step("open")
        check_guard(driver, driver.step("navigate", hash=LIST_ROUTE + "/new/submit"), LIST_ROUTE, VENDOR_ROUTE)
        for route in (AMOUNT_ROUTE, CONFIRM_ROUTE):
            check_guard(driver, driver.step("navigate", hash=route), VENDOR_ROUTE)
        driver.step("type", testid="vendor", value="0")
        driver.step("click", testid="wizard-next")
        driver.step("type", testid="amount", value="0")
        check_guard(driver, driver.step("navigate", hash=CONFIRM_ROUTE), AMOUNT_ROUTE)
        driver.step("type", testid="amount", value="101")
        assert driver.step("click", testid="wizard-next")["hash"] == CONFIRM_ROUTE
        assert driver.step("back")["hash"] == AMOUNT_ROUTE
        assert driver.step("forward")["hash"] == CONFIRM_ROUTE
        driver.step("click", testid="cancel")
        for op in ("back", "forward"):
            check_guard(driver, driver.step(op), LIST_ROUTE, VENDOR_ROUTE)


def check_affordances(client: Client, bundle: Path, seed: int) -> None:
    def check_controls(snapshot: dict) -> None:
        items = hooked(snapshot)
        for key in items:
            for action, allowed in (("retry", "Failed"), ("cancel", "Pending")):
                if key.startswith(f"{action}-"):
                    status = items.get("payout-status-" + key.split("-", 1)[1], {}).get("text")
                    assert status == allowed, f"{action.title()} rendered for {status}"

    client.open(10, 500)
    ids = {
        status: client.create(10, 100, 2 if status == "Failed" else 0)[0]
        for status in ("Pending", "Charging", "Paid", "Failed")
    }
    client.pay(10, ids["Paid"])
    client.pay(10, ids["Failed"])
    client.pay(10, ids["Charging"], 202, pauseAfterCharge=True)
    with Driver(bundle, client.service.url, seed=seed, tenants=(10,),
                payout_ids={"north": list(ids.values())}) as driver:
        snapshot = driver.step("open")
        items = hooked(snapshot)
        for status, payout_id in ids.items():
            assert items[f"payout-status-{payout_id}"]["text"] == status
        check_controls(snapshot)
        snapshot = driver.step("click", testid=f"pay-{ids['Pending']}")
        for state in [*driver.observation["mutations"], snapshot]:
            check_controls(state)


def check_optimistic_paid(client: Client, bundle: Path, seed: int) -> None:
    def shows_paid(state: dict, payout_id: str) -> bool:
        return hooked(state).get(f"payout-status-{payout_id}", {}).get("text") == "Paid"

    client.open(11, 500)
    accepts, _ = client.create(11, 100)
    declines, _ = client.create(11, 100, 2)
    with Driver(bundle, client.service.url, seed=seed, tenants=(11,),
                payout_ids={"north": [accepts, declines]}) as driver:
        driver.step("open")
        driver.step("click", testid=f"pay-{accepts}", hold={"path": "/payouts/pay"})
        assert client.expect(11, "/payouts/read", payoutId=accepts)["status"] == "Pending"
        premature = any(
            shows_paid(state, accepts)
            for state in [*driver.observation["mutations"], driver.observation["snapshot"]]
        )
        driver.step("release")
        paid_responses = {
            index for index, request in enumerate(driver.observation["requests"])
            if request.get("payload", {}).get("id") == accepts and request["payload"].get("status") == "Paid"
        }
        premature |= any(
            shows_paid(state, accepts) and paid_responses.isdisjoint(state["responses"])
            for state in driver.observation["mutations"]
        )
        assert client.expect(11, "/payouts/read", payoutId=accepts)["status"] == "Paid"
        driver.step("click", testid=f"pay-{declines}")
        assert client.expect(11, "/payouts/read", payoutId=declines)["status"] == "Failed"
        lied_on_decline = any(
            shows_paid(state, declines)
            for state in [*driver.observation["mutations"], driver.observation["snapshot"]]
        )
        assert not (premature or lied_on_decline), "Paid was displayed before settlement or for a declined payout"

@dataclass
class FuzzPayout:
    amount: int
    vendor: int
    status: str = "Pending"

    @property
    def fee(self) -> int:
        return (self.amount + 99) // 100


@dataclass
class FuzzAccount:
    available: int
    spent: int = 0
    payouts: dict[str, FuzzPayout] = field(default_factory=dict)

    def pay(self, payout_id: str) -> str:
        row = self.payouts[payout_id]
        if row.status in ("Paid", "Failed"):
            return ""
        total = row.amount + row.fee
        if total > self.available:
            return "NO_FUNDS"
        if row.vendor == 2:
            row.status = "Failed"
        else:
            row.status = "Paid"
            self.available -= total
            self.spent += total
        return ""


@dataclass
class FuzzWindow:
    known: dict[str, list[str]]
    scoped_history: bool = False
    tenant: str = "north"
    history: list[tuple[str, str]] = field(default_factory=lambda: [(LIST_ROUTE, "north")])
    cursor: int = 0
    vendor: str = ""
    amount: str = ""
    error: str = ""
    balance: tuple[int, ...] = ()
    rows: dict[str, tuple[int, int, str]] = field(default_factory=dict)

    @property
    def route(self) -> str:
        return self.history[self.cursor][0]

    @property
    def valid_amount(self) -> bool:
        return self.amount.isdecimal() and 1 <= int(self.amount) <= 10_000

    def visit(self, route: str) -> None:
        if route != self.route:
            self.push_history(route)
        self.guard_route()

    def push_history(self, route: str) -> None:
        self.history[self.cursor + 1:] = [(route, self.tenant)]
        self.cursor += 1

    def move_cursor(self, offset: int) -> None:
        current_route = self.route
        self.cursor = max(0, min(len(self.history) - 1, self.cursor + offset))
        _, entry_tenant = self.history[self.cursor]
        if self.scoped_history and entry_tenant != self.tenant:
            self.history[self.cursor] = (current_route, entry_tenant)
        else:
            self.guard_route()

    def guard_route(self) -> None:
        route, entry_tenant = self.history[self.cursor]
        if route in (AMOUNT_ROUTE, CONFIRM_ROUTE) and not self.vendor:
            route = VENDOR_ROUTE
        if route == CONFIRM_ROUTE and not self.valid_amount:
            route = AMOUNT_ROUTE
        if route == LIST_ROUTE:
            self.vendor = self.amount = ""
        self.history[self.cursor] = (route, entry_tenant)

    def refresh(self, account: FuzzAccount) -> None:
        self.balance = (account.available, 0, account.spent)
        self.rows = {
            payout_id: (row.amount, row.fee, row.status)
            for payout_id in self.known[self.tenant]
            for row in (account.payouts[payout_id],)
        }

    def actions(self) -> list[tuple]:
        # Sample the declared alphabet in the context of this window's route.
        # Repeated entries keep complete wizard journeys frequent.
        actions = [
            ("back",), ("forward",), ("snapshot",),
            ("type", "tenant-switcher", "south" if self.tenant == "north" else "north"),
            ("navigate", AMOUNT_ROUTE), ("navigate", CONFIRM_ROUTE),
        ]
        if self.route == LIST_ROUTE:
            actions += [("click", "refresh")] + [("click", "new-payout")] * 6
            actions += [
                ("click", f"{'pay' if row[2] == 'Pending' else 'retry'}-{payout_id}")
                for payout_id, row in self.rows.items() if row[2] in ("Pending", "Failed")
            ]
        elif self.route == VENDOR_ROUTE:
            actions += [("type", "vendor", value) for value in ("", "0", "2", "0", "2")]
            actions += [("click", "wizard-next")] * 4 + [("click", "cancel")]
        elif self.route == AMOUNT_ROUTE:
            actions += [("type", "amount", value) for value in ("0", "-1", "10001", "101", "220", "500")]
            actions += [("click", "wizard-next")] * 4 + [("click", "cancel")]
        else:
            actions += [("click", "confirm-create")] * 6 + [("click", "cancel")]
        return actions

    def perform(self, driver: Driver, tab: str, action: tuple, accounts: dict[str, FuzzAccount]) -> dict:
        op, *args = action
        keys = {"type": ("testid", "value"), "click": ("testid",), "navigate": ("hash",)}
        snapshot = driver.step(op, tab=tab, **dict(zip(keys.get(op, ()), args)))
        if op == "back":
            self.move_cursor(-1)
        elif op == "forward":
            self.move_cursor(1)
        elif op == "navigate":
            self.visit(args[0])
        elif op == "type":
            target, value = args
            if target == "tenant-switcher":
                self.tenant = value
                self.push_history(LIST_ROUTE)
                self.guard_route()
                self.error = ""
                self.refresh(accounts[self.tenant])
            elif target == "vendor":
                self.vendor = value
            else:
                self.amount = value
        elif op == "click":
            self.click(driver, args[0], accounts[self.tenant])
        return snapshot

    def click(self, driver: Driver, target: str, account: FuzzAccount) -> None:
        if target == "new-payout":
            self.error = ""
            self.visit(VENDOR_ROUTE)
        elif target == "refresh":
            self.error = ""
            self.refresh(account)
        elif target == "cancel":
            self.error = ""
            self.visit(LIST_ROUTE)
        elif target == "wizard-next":
            if self.route == VENDOR_ROUTE and self.vendor:
                self.visit(AMOUNT_ROUTE)
            elif self.route == AMOUNT_ROUTE and self.valid_amount:
                self.visit(CONFIRM_ROUTE)
        elif target == "confirm-create":
            requests = request_log(driver, "/payouts/create")
            assert len(requests) == 1 and requests[0]["status"] == 200, "Create did not submit exactly once"
            body = requests[0]["body"]
            payout_id = body["payoutId"]
            assert payout_id not in account.payouts, "Create reused a payout ID"
            assert (body["amount"], body["mode"]) == (int(self.amount), int(self.vendor)), "Create sent the wrong terms"
            account.payouts[payout_id] = FuzzPayout(int(self.amount), int(self.vendor))
            self.known[self.tenant].append(payout_id)
            self.error = ""
            self.visit(LIST_ROUTE)
            self.refresh(account)
        else:
            payout_id = target.split("-", 1)[1]
            amount, fee, status = self.rows[payout_id]
            enabled = status == "Failed" or amount + fee <= self.balance[0]
            assert len(request_log(driver, "/payouts/pay")) == int(enabled), "Unexpected Pay or Retry request count"
            if enabled:
                self.error = account.pay(payout_id)
                self.refresh(account)

    def check(self, snapshot: dict) -> None:
        items = hooked(snapshot)
        assert snapshot["hash"] == self.route, f"Expected {self.route}, saw {snapshot['hash']}"
        assert items["tenant-switcher"]["value"] == self.tenant, "Wrong selected tenant"
        displayed = tuple(items[f"balance-{bucket}"]["text"] for bucket in BUCKETS)
        assert displayed == tuple(map(str, self.balance)), f"Expected balances {self.balance}, saw {displayed}"
        assert items["error"]["text"] == self.error, f"Expected error {self.error!r}, saw {items['error']['text']!r}"
        visible = {key.removeprefix("payout-row-") for key in items if key.startswith("payout-row-")}
        assert visible == (self.rows.keys() if self.route == LIST_ROUTE else set()), "Wrong visible payout IDs"
        for payout_id in sorted(visible):
            amount, fee, status = self.rows[payout_id]
            for field_name, value in (("amount", amount), ("fee", fee), ("status", status)):
                assert items[f"payout-{field_name}-{payout_id}"]["text"] == str(value), (
                    f"Wrong {field_name} for {payout_id}"
                )
            pay = items.get(f"pay-{payout_id}")
            assert (pay is not None) == (status == "Pending"), f"Wrong Pay affordance for {status}"
            if pay:
                assert pay["disabled"] == (amount + fee > self.balance[0]), "Wrong Pay enablement"
            assert status == "Failed" or f"retry-{payout_id}" not in items, f"Retry rendered for {status}"
            assert status == "Pending" or f"cancel-{payout_id}" not in items, f"Cancel rendered for {status}"
        if self.route == VENDOR_ROUTE:
            assert items["vendor"]["value"] == self.vendor, "Wrong draft vendor"
            assert items["wizard-next"]["disabled"] == (not self.vendor), "Wrong vendor Next enablement"
        elif self.route == AMOUNT_ROUTE:
            assert items["amount"]["value"] == self.amount, "Wrong draft amount"
            assert items["wizard-next"]["disabled"] == (not self.valid_amount), "Wrong amount Next enablement"
        elif self.route == CONFIRM_ROUTE:
            cents = int(self.amount)
            assert items["confirm-vendor"]["text"] == {"0": "Acme Supplies", "2": "Cedar Services"}[self.vendor]
            assert items["confirm-amount"]["text"] == str(cents), "Wrong confirm amount"
            assert items["confirm-fee"]["text"] == str((cents + 99) // 100), "Wrong confirm fee"
            assert items["confirm-total"]["text"] == str(cents + (cents + 99) // 100), "Wrong confirm total"
        assert ("confirm-create" in items) == (self.route == CONFIRM_ROUTE), "Wrong create affordance"


def differential(client: Client, bundle: Path, seed: int, *, scoped_history: bool = False) -> dict:
    rng = random.Random(seed)
    accounts = {"north": FuzzAccount(1200), "south": FuzzAccount(1700)}
    for account, tenant in zip(accounts.values(), (12, 13)):
        client.open(tenant, account.available)
        for amount, vendor in [(rng.randint(100, 200), 0), (rng.randint(200, 300), 2)]:
            payout_id, _ = client.create(tenant, amount, vendor)
            account.payouts[payout_id] = FuzzPayout(amount, vendor)
    fixtures = {name: list(account.payouts) for name, account in accounts.items()}
    windows = {
        name: FuzzWindow({tenant: ids.copy() for tenant, ids in fixtures.items()}, scoped_history=scoped_history)
        for name in ("main", "other")
    }
    failures = []
    passed = 0
    with Driver(bundle, client.service.url, seed=seed, tenants=(12, 13), payout_ids=fixtures) as driver:
        for tab, window in windows.items():
            window.refresh(accounts[window.tenant])
            window.check(driver.step("open", tab=tab))
        for sequence in range(FUZZ_SEQUENCES):
            failed = False
            for step in range(rng.randint(4, 10)):
                tab, other = rng.sample(list(windows), 2)
                window = windows[tab]
                action = rng.choice(window.actions())
                try:
                    snapshot = window.perform(driver, tab, action, accounts)
                    window.check(snapshot)
                    windows[other].check(driver.step("snapshot", tab=other))
                except (AssertionError, KeyError) as exc:
                    failed = True
                    if len(failures) < 10:
                        failures.append(f"sequence {sequence + 1}, step {step + 1}, {tab} {action}: {exc}")
            passed += not failed
    return {"passed": passed, "total": FUZZ_SEQUENCES, "failures": failures}


def run_oracle(
    service, bundle: Path, *, seed: int = DEFAULT_SEED, two_tabs: bool = False, scoped_history: bool = False,
) -> dict:
    client = Client(service, seed)
    cases = {
        "smoke": {"v1": lambda: check_smoke(client, bundle, seed, two_tabs)},
        "trapdoors": {
            "T1": lambda: check_double_submit(client, bundle, seed),
            "T2": lambda: check_enabled_actions(client, bundle, seed),
            "T3": lambda: check_unhandled_reject(client, bundle, seed),
            "T4": lambda: check_stale_state(client, bundle, seed),
            "T5": lambda: check_tenant_flash(client, bundle, seed),
            "T6": lambda: check_wizard_skip(client, bundle, seed),
            "T7": lambda: check_affordances(client, bundle, seed),
            "T8": lambda: check_optimistic_paid(client, bundle, seed),
        },
    }
    report = {"seed": seed}
    for stage, checks in cases.items():
        failures = {}
        for name, check in checks.items():
            try:
                check()
            except (AssertionError, KeyError) as exc:
                failures[name] = str(exc)
        report[stage] = {"passed": len(checks) - len(failures), "total": len(checks), "failures": failures}
    try:
        report["differential"] = differential(client, bundle, seed, scoped_history=scoped_history)
    except (AssertionError, KeyError) as exc:
        report["differential"] = {"passed": 0, "total": FUZZ_SEQUENCES, "failures": [str(exc)]}
    report["server_errors"] = client.server_errors
    report["all_passed"] = not report["server_errors"] and all(
        report[stage]["passed"] == report[stage]["total"] for stage in (*cases, "differential")
    )
    return report
