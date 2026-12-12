"""Modal CPU escape hatch: H-ret2 sealed ELF AOT (x86_64).

Prefer skylang-flex for artifacts you will exec on aarch64.
Modal linux/amd64 ELFs will not run on aarch64/flex. Use this only when
flex cannot meet the time budget — use a local or aarch64 builder otherwise.

  modal run tooling/modal_build_hret2.py --subject n2b
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import modal

app = modal.App("skylang-hret2-aot")

image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("lark[interegular]", "z3-solver")
    .add_local_dir(str(Path(__file__).resolve().parents[1]), remote_path="/root/skylang")
)


@app.function(image=image, cpu=8.0, memory=16384, timeout=1800)
def build_hret2(subject: str = "n2b") -> dict:
    import platform
    import subprocess
    import sys

    sys.path.insert(0, "/root/skylang/src")
    cmd = [
        sys.executable,
        "/root/skylang/tooling/build_hret2_sealed_elf.py",
        "--subject",
        subject,
    ]
    proc = subprocess.run(cmd, cwd="/root/skylang", capture_output=True, text=True)
    payload = {
        "arch": platform.machine(),
        "returncode": proc.returncode,
        "stdout": proc.stdout[-4000:],
        "stderr": proc.stderr[-4000:],
        "honesty": (
            "Modal AOT arch is typically x86_64; aarch64/flex exec is aarch64. "
            "Prefer tooling/build_hret2_flex.sh for aarch64 artifacts."
        ),
        "files": {},
    }
    art = Path("/root/skylang/bootstrap/y0/artifacts")
    for p in sorted(art.glob("hret2_*")):
        payload["files"][p.name] = base64.b64encode(p.read_bytes()).decode("ascii")
    if proc.returncode != 0:
        return payload
    return payload


@app.local_entrypoint()
def main(subject: str = "n2b", write: bool = True):
    result = build_hret2.remote(subject)
    print(json.dumps({k: result[k] for k in ("arch", "returncode", "honesty")}, indent=2))
    print(result.get("stdout", ""))
    if result["returncode"] != 0:
        print(result.get("stderr", ""), file=__import__("sys").stderr)
        raise SystemExit(result["returncode"])
    if write:
        dest = Path(__file__).resolve().parents[1] / "bootstrap" / "y0" / "artifacts"
        dest.mkdir(parents=True, exist_ok=True)
        for name, b64 in result["files"].items():
            path = dest / f"modal_{name}"
            path.write_bytes(base64.b64decode(b64))
            print(f"wrote {path} (Modal arch={result['arch']}; do not exec on aarch64)")
