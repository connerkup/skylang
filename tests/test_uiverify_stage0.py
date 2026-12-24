"""UIVerify's zero-spend browser-free acceptance checks."""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from benchmarks.uiverify.oracle import (
    AMOUNT_ROUTE, CONFIRM_ROUTE, DEFAULT_SEED, ROOT, VENDOR_ROUTE, Driver, element, run_oracle,
)
from benchmarks.uiverify.run_uiverify import ARMS, backend, prepared_backend, stage0_frontend


def test_uiverify_contract_is_byte_identical():
    canonical = {
        path.name: path.read_bytes() for path in (ROOT / "docs").iterdir()
        if path.name != "TICKET_UIVERIFY_PRODUCT.md"
    }
    assert canonical.keys() == {"TICKET_UIVERIFY.md", "ui_contract.md", "policies.md"}
    for arm in ARMS.values():
        assert {path.name: path.read_bytes() for path in (arm / "docs").iterdir()} == canonical


@pytest.fixture(scope="module", params=["react", "reference", "skylang-reference"])
def bundle(request, tmp_path_factory):
    return request.param, stage0_frontend(request.param, tmp_path_factory.mktemp("bundle") / "console.js")


def test_uiverify_wizard_history_and_cancel(bundle):
    arm, bundle = bundle
    requests = []

    class Accounts(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(self.path)
            self.rfile.read(int(self.headers["Content-Length"]))
            payload = b'{"available":500,"reserved":0,"spent":0}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Accounts) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            with Driver(bundle, f"http://127.0.0.1:{server.server_port}") as driver:
                driver.step("open")
                assert driver.step("navigate", hash="#/payouts/new/submit")["hash"] == "#/payouts"
                assert driver.step("navigate", hash=CONFIRM_ROUTE)["hash"] == VENDOR_ROUTE
                assert element(driver.step("snapshot"), "wizard-next")["disabled"]
                driver.step("type", testid="vendor", value="0")
                assert driver.step("click", testid="wizard-next")["hash"] == AMOUNT_ROUTE
                snapshot = driver.step("type", testid="amount", value="10001")
                assert element(snapshot, "wizard-next")["disabled"]
                driver.step("type", testid="amount", value="101")
                assert driver.step("click", testid="wizard-next")["hash"] == CONFIRM_ROUTE
                snapshot = driver.step("back")
                assert snapshot["hash"] == AMOUNT_ROUTE
                assert element(snapshot, "amount")["value"] == "101"
                assert driver.step("forward")["hash"] == CONFIRM_ROUTE
                assert driver.step("click", testid="cancel")["hash"] == "#/payouts"
                assert driver.step("back")["hash"] == VENDOR_ROUTE
                assert element(driver.step("snapshot"), "vendor")["value"] == ""
                assert driver.step("forward")["hash"] == "#/payouts"
                assert driver.step("type", testid="tenant-switcher", value="south")["hash"] == "#/payouts"
                assert driver.step("back")["hash"] == "#/payouts"
                snapshot = driver.step("back")
                assert snapshot["hash"] == ("#/payouts" if arm == "skylang-reference" else VENDOR_ROUTE)
                assert element(snapshot, "tenant-switcher")["value"] == "south"
        finally:
            server.shutdown()
            thread.join()
    assert requests == ["/accounts/read", "/accounts/read"]


@pytest.fixture(scope="module")
def prepared():
    with prepared_backend() as artifacts:
        yield artifacts


requires_postgres = pytest.mark.skipif(
    not os.environ.get("LX_DATABASE_URL"), reason="PostgreSQL 16 integration job required",
)


@requires_postgres
@pytest.mark.parametrize("arm", ["react", "reference"])
def test_uiverify_stage0(prepared, tmp_path, arm):
    bundle = stage0_frontend(arm, tmp_path / "console.js")
    reports = []
    for index in range(2):
        work = tmp_path / str(index)
        work.mkdir()
        with backend(prepared, work) as service:
            report = run_oracle(service, bundle, seed=DEFAULT_SEED, two_tabs=True)
        reports.append(report)
    assert json.dumps(reports[0]) == json.dumps(reports[1])
    assert report["smoke"] == {"passed": 1, "total": 1, "failures": {}}
    assert report["trapdoors"]["total"] == 8
    assert report["differential"]["total"] == 200
    assert report["server_errors"] == []
    if arm == "reference":
        assert report["all_passed"], report
        assert report["differential"]["passed"] == 200
    else:
        assert report["trapdoors"]["passed"] <= 5, report
