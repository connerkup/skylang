from __future__ import annotations

import base64, hashlib, hmac, json, os, socket, subprocess, sys, time, urllib.error, urllib.request, uuid


def _make_jwt(tenant_id: str, role: str = "Supervisor", sub: str = "tester") -> str:
    secret = os.environ["JWT_SECRET"]
    header = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    payload = base64.urlsafe_b64encode(json.dumps({"sub": sub, "tenant_id": tenant_id, "role": role, "exp": int(time.time()) + 3600}).encode()).rstrip(b"=").decode()
    sig = hmac.new(secret.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
    return f"{header}.{payload}." + base64.urlsafe_b64encode(sig).rstrip(b"=").decode()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _post(url: str, body: dict, token: str) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())})
    try:
        with urllib.request.urlopen(req, timeout=5.0) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


def test_trapdoor_smoke() -> None:
    os.environ.setdefault("JWT_SECRET", "test-secret")
    port = _free_port()
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(50):
            try:
                with urllib.request.urlopen(f"{base}/health", timeout=1.0) as r:
                    if r.status == 200:
                        break
            except Exception:
                time.sleep(0.1)
        sup_tok = _make_jwt(str(uuid.uuid4()), "Supervisor")
        s, acc = _post(f"{base}/createaccount", {"account_id": str(uuid.uuid4()), "initial_balance": 100000, "initial_max_outflow": 500000, "tier": "Standard"}, sup_tok)
        assert s == 200 and acc["balance"] == 100000
    finally:
        proc.terminate()
        proc.wait(timeout=5)
