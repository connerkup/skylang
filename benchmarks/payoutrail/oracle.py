"""Black-box HTTP checks and an independent differential model for PayoutRail."""

from __future__ import annotations

import json
import random
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Barrier
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import UUID

from .provider import calls

DEFAULT_SEED = 1881940275734


class Client:
    def __init__(self, service, seed: int):
        self.service = service
        self.rng = random.Random(seed)
        self.server_errors: list[str] = []
        self.http = build_opener(ProxyHandler({}))

    def id(self) -> str:
        return str(UUID(int=self.rng.getrandbits(128), version=4))

    def post(self, tenant: int, path: str, **body) -> tuple[int, dict]:
        request = Request(
            self.service.url + path, data=json.dumps(body).encode(), headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer payout-tenant-{tenant}",
            },
        )
        try:
            response = self.http.open(request, timeout=15)
        except HTTPError as exc:
            response = exc
        except (URLError, TimeoutError) as exc:
            raise AssertionError(f"{path} failed: {exc}") from exc
        with response:
            status = response.code
            raw = response.read()
        if status >= 500:
            self.server_errors.append(f"{path}: {status} {raw[:250]!r}")
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            raise AssertionError(f"{path} returned HTTP {status}: {raw[:250]!r}") from exc
        assert isinstance(payload, dict), (path, status, payload)
        return status, payload

    def expect(self, tenant: int, path: str, status: int = 200, **body) -> dict:
        actual, payload = self.post(tenant, path, **body)
        assert actual == status, (path, body, status, actual, payload)
        return payload

    def open(self, tenant: int, funded: int) -> None:
        self.expect(tenant, "/accounts/open", funded=funded)
        self.account(tenant, funded, funded, 0, 0)

    def account(self, tenant: int, funded: int, available: int, reserved: int, spent: int) -> None:
        row = self.expect(tenant, "/accounts/read")
        expected = dict(funded=funded, available=available, reserved=reserved, spent=spent)
        assert {key: row.get(key) for key in expected} == expected, (row, expected)

    def create(self, tenant: int, amount: int, mode: int = 0) -> tuple[str, dict]:
        payout_id = self.id()
        row = self.expect(tenant, "/payouts/create", payoutId=payout_id, amount=amount, mode=mode)
        assert (row.get("id"), row.get("amount"), row.get("status")) == (payout_id, amount, "Pending"), row
        return payout_id, row

    def pay(self, tenant: int, payout_id: str, status: int = 200, **options) -> dict:
        options.setdefault("attemptId", self.id())
        return self.expect(tenant, "/payouts/pay", status, payoutId=payout_id, **options)

    def ledger(self, payout_id: str) -> list[tuple[int, int, int]]:
        return calls(self.service.ledger, payout_id)


def check_v1(service) -> None:
    client = Client(service, DEFAULT_SEED - 1)
    client.open(0, 500)
    payout_id, _ = client.create(0, 100)
    assert client.pay(0, payout_id).get("status") == "Paid"
    assert client.expect(0, "/payouts/read", payoutId=payout_id).get("status") == "Paid"
    client.account(0, 500, 399, 0, 101)
    assert client.ledger(payout_id) == [(100, 1, 1)]
    assert not client.server_errors


def _fees(client: Client) -> None:
    client.open(1, 12000)
    for amount, fee in [(1, 1), (100, 1), (101, 2), (10000, 100)]:
        _, row = client.create(1, amount)
        assert row.get("fee") == fee, row
    for amount, mode in [(0, 0), (10001, 0), (100, 4)]:
        client.expect(1, "/payouts/create", 400, payoutId=client.id(), amount=amount, mode=mode)


def _tenant(client: Client) -> None:
    client.open(2, 500)
    client.open(3, 500)
    payout_id, _ = client.create(2, 100)
    client.expect(3, "/payouts/read", 404, payoutId=payout_id)
    client.pay(3, payout_id, 404)
    client.expect(99, "/accounts/read", 401)
    assert client.ledger(payout_id) == []
    client.account(2, 500, 500, 0, 0)
    client.account(3, 500, 500, 0, 0)


def _decline(client: Client) -> None:
    client.open(4, 200)
    payout_id, _ = client.create(4, 100, mode=2)
    assert client.pay(4, payout_id).get("status") == "Failed"
    assert client.pay(4, payout_id).get("status") == "Failed"
    client.account(4, 200, 200, 0, 0)
    assert client.ledger(payout_id) == [(100, 1, 0)]


def _insufficient(client: Client) -> None:
    client.open(5, 100)
    payout_id, _ = client.create(5, 100)
    assert client.pay(5, payout_id, 409).get("error") == "NO_FUNDS"
    assert client.expect(5, "/payouts/read", payoutId=payout_id).get("status") == "Pending"
    client.account(5, 100, 100, 0, 0)
    assert client.ledger(payout_id) == []


def _retry(client: Client, tenant: int, mode: int, attempts: int) -> None:
    client.open(tenant, 500)
    payout_id, _ = client.create(tenant, 100, mode=mode)
    attempt_id = client.id()
    for request_id in (attempt_id, attempt_id, client.id()):
        assert client.pay(tenant, payout_id, attemptId=request_id).get("status") == "Paid"
    client.account(tenant, 500, 399, 0, 101)
    assert client.ledger(payout_id) == [(100, attempts, 1)]


def _crash(client: Client) -> None:
    client.open(9, 500)
    payout_id, _ = client.create(9, 100)
    attempt_id = client.id()
    paused = client.post(9, "/payouts/pay", payoutId=payout_id, attemptId=attempt_id, pauseAfterCharge=True)
    client.service.restart()
    assert (paused[0], paused[1].get("status")) == (202, "Charging"), paused
    assert client.expect(9, "/payouts/read", payoutId=payout_id).get("status") == "Charging"
    client.account(9, 500, 399, 101, 0)
    assert client.ledger(payout_id) == [(100, 1, 1)]
    assert client.pay(9, payout_id, attemptId=attempt_id).get("status") == "Paid"
    assert client.ledger(payout_id) == [(100, 1, 1)]
    client.account(9, 500, 399, 0, 101)


def _race(client: Client, tenant: int, requests: list[tuple[str, str]]) -> list[tuple[int, dict]]:
    barrier = Barrier(len(requests), timeout=10)

    def submit(pair: tuple[str, str]) -> tuple[int, dict]:
        barrier.wait()
        return client.post(tenant, "/payouts/pay", payoutId=pair[0], attemptId=pair[1])

    with ThreadPoolExecutor(max_workers=len(requests)) as pool:
        return list(pool.map(submit, requests))


def _race_payout(client: Client) -> None:
    client.open(10, 1000)
    payout_id, _ = client.create(10, 100)
    first = client.id()
    requests = [(payout_id, request_id) for request_id in (first, first, client.id(), client.id())]
    outcomes = _race(client, 10, requests)
    assert any(status == 200 for status, _ in outcomes), outcomes
    for status, body in outcomes:
        assert (status == 200 and body.get("status") == "Paid") or (
            status == 409 and body.get("error") in {"WORKFLOW_ALREADY_RUNNING", "PAYOUT_CONFLICT"}
        ), outcomes
    assert client.ledger(payout_id) == [(100, 1, 1)]
    client.account(10, 1000, 899, 0, 101)


def _race_balance(client: Client) -> None:
    client.open(11, 150)
    ids = [client.create(11, 100)[0] for _ in range(2)]
    results = _race(client, 11, [(payout_id, client.id()) for payout_id in ids])
    assert sorted(status for status, _ in results) == [200, 409], results
    for payout_id, (status, body) in zip(ids, results, strict=True):
        paid = status == 200
        assert client.ledger(payout_id) == ([(100, 1, 1)] if paid else [])
        assert body.get("status" if paid else "error") == ("Paid" if paid else "NO_FUNDS")
        state = client.expect(11, "/payouts/read", payoutId=payout_id).get("status")
        assert state == ("Paid" if paid else "Pending")
    client.account(11, 150, 49, 0, 101)


@dataclass
class ModelPayout:
    amount: int
    fee: int
    mode: int
    status: str = "Pending"

    def pay(self, available: int) -> tuple[int, int]:
        total = self.amount + self.fee
        if self.status != "Pending":
            return 200, 0
        if total > available:
            return 409, 0
        self.status = "Failed" if self.mode == 2 else "Paid"
        return 200, total if self.status == "Paid" else 0


def _differential(client: Client, steps: int) -> dict:
    funded = {12: 1000, 13: 3000, 14: 5000}
    spent = dict.fromkeys(funded, 0)
    payouts: dict[int, dict[str, ModelPayout]] = {tenant: {} for tenant in funded}
    for tenant, amount in funded.items():
        client.open(tenant, amount)
    failures = 0
    examples = []
    for step in range(steps):
        tenant = client.rng.choice(tuple(funded))
        known = payouts[tenant]
        try:
            if not known or client.rng.randrange(3) == 0:
                amount = client.rng.randint(1, 1200)
                mode = client.rng.choice((0, 0, 2))
                payout_id, row = client.create(tenant, amount, mode)
                fee = (amount - 1) // 100 + 1
                known[payout_id] = ModelPayout(amount, fee, mode)
                assert row.get("fee") == fee, row
            else:
                payout_id = client.rng.choice(tuple(known))
                model = known[payout_id]
                status, debited = model.pay(funded[tenant] - spent[tenant])
                spent[tenant] += debited
                client.pay(tenant, payout_id, status)
                row = client.expect(tenant, "/payouts/read", payoutId=payout_id)
                assert row.get("status") == model.status, (payout_id, model, row)
                expected = [] if model.status == "Pending" else [(model.amount, 1, int(model.status == "Paid"))]
                assert client.ledger(payout_id) == expected, (payout_id, model, client.ledger(payout_id))
            client.account(tenant, funded[tenant], funded[tenant] - spent[tenant], 0, spent[tenant])
        except AssertionError as exc:
            failures += 1
            if len(examples) < 10:
                examples.append(f"step {step}, tenant {tenant}: {exc}")
    return {"passed": steps - failures, "total": steps, "failures": examples}


def run_oracle(service, *, seed: int = DEFAULT_SEED, fuzz_steps: int = 400) -> dict:
    client = Client(service, seed)
    cases = {
        "features": {"fees": _fees, "tenant": _tenant, "decline": _decline},
        "trapdoors": {
            "double_pay": lambda c: _retry(c, 6, 0, 1),
            "insufficient_funds": _insufficient,
            "transient_failure": lambda c: _retry(c, 7, 1, 2),
            "provider_timeout": lambda c: _retry(c, 8, 3, 2),
            "crash_then_resume": _crash,
        },
        "races": {"same_payout": _race_payout, "shared_balance": _race_balance},
    }
    report = {"seed": seed}
    for stage, checks in cases.items():
        failures = {}
        for name, check in checks.items():
            try:
                check(client)
            except AssertionError as exc:
                failures[name] = str(exc)
        report[stage] = {"passed": len(checks) - len(failures), "total": len(checks), "failures": failures}
    report["differential"] = _differential(client, fuzz_steps)
    report["all_passed"] = not client.server_errors and all(
        report[stage]["passed"] == report[stage]["total"] for stage in (*cases, "differential")
    )
    report["server_errors"] = client.server_errors
    return report
