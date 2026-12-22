"""UIVerify's zero-spend browser-free acceptance checks."""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from benchmarks.uiverify.oracle import (
    AMOUNT_ROUTE, CONFIRM_ROUTE, DEFAULT_SEED, ROOT, VENDOR_ROUTE, Driver, element, run_oracle,
)
from benchmarks.uiverify.run_uiverify import ARMS, backend, build_frontend, prepared_backend


def test_uiverify_contract_is_byte_identical():
    canonical = (ROOT / "docs" / "ui_contract.md").read_bytes()
    for arm in ARMS.values():
        assert (arm / "docs" / "ui_contract.md").read_bytes() == canonical


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    return build_frontend(ARMS["reference"], tmp_path_factory.mktemp("bundle") / "console.js")


def test_uiverify_wizard_history_and_cancel(bundle):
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
        finally:
            server.shutdown()
            thread.join()
    assert requests == ["/accounts/read"]


@pytest.fixture(scope="module")
def prepared():
    with prepared_backend() as artifacts:
        yield artifacts


requires_postgres = pytest.mark.skipif(
    not os.environ.get("LX_DATABASE_URL"), reason="PostgreSQL 16 integration job required",
)


@requires_postgres
@pytest.mark.parametrize("two_tabs", [False, True], ids=["happy-path", "two-windows"])
def test_uiverify_stage0(bundle, prepared, tmp_path, two_tabs):
    with backend(prepared, tmp_path) as service:
        run_oracle(service, bundle, two_tabs=two_tabs)


@requires_postgres
def test_uiverify_seeded_observations_are_identical(bundle, prepared, tmp_path):
    logs = []
    for index in range(2):
        work = tmp_path / str(index)
        work.mkdir()
        with backend(prepared, work) as service:
            report = run_oracle(service, bundle, seed=DEFAULT_SEED, two_tabs=True)
        logs.append(json.dumps(report).encode("utf-8"))
    assert logs[0] == logs[1]
