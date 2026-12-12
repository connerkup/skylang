from pathlib import Path
import subprocess
import modal

app = modal.App("skylang-runner")

# Build container image with python dependencies
image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("pytest", "pytest-xdist", "lark[interegular]", "z3-solver", "anyio")
    .add_local_dir(str(Path(__file__).resolve().parents[1]), remote_path="/root/skylang")
)

@app.function(
    image=image,
    cpu=16.0,
    memory=32768,
    timeout=1200,
)
def run_pytest_remote(test_target: str = "tests/test_y0_bootstrap.py"):
    """Runs pytest on high-core (16 vCPU) serverless Modal container."""
    cmd = ["pytest", "-n", "16", "-v", test_target]
    print(f"Running remote command: {' '.join(cmd)}")
    res = subprocess.run(cmd, cwd="/root/skylang", capture_output=True, text=True)
    print(res.stdout)
    if res.stderr:
        print(res.stderr)
    return res.returncode

@app.local_entrypoint()
def main(target: str = "tests/test_y0_bootstrap.py"):
    print(f"🚀 Spawning 16-CPU Modal worker for {target}...")
    exit_code = run_pytest_remote.remote(target)
    if exit_code == 0:
        print("✅ Remote test execution passed!")
    else:
        print(f"❌ Remote test execution failed with exit code {exit_code}")
