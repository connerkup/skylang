"""Release packaging and version-parity verification tests."""

from __future__ import annotations

from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tooling"))

from check_release_versions import check_versions  # noqa: E402


def test_all_release_manifests_share_one_version():
    versions = check_versions()
    assert len(set(versions.values())) == 1
    assert len(versions) == 11
    assert "packaging/homebrew/skylang.rb" in versions
    assert "packaging/npx/package.json" in versions


def test_rust_crates_carry_complete_publish_metadata():
    for crate in ("skylang-e3", "skylang-core", "skylang-wasm"):
        toml_text = (ROOT / "rust" / "crates" / crate / "Cargo.toml").read_text(encoding="utf-8")
        assert "repository.workspace = true" in toml_text
        assert "homepage.workspace = true" in toml_text
        assert "license.workspace = true" in toml_text
        assert "description =" in toml_text


def test_vscode_extension_has_license_and_ignore_files():
    assert (ROOT / "editors" / "vscode" / "LICENSE").is_file()
    assert (ROOT / "editors" / "vscode" / ".vscodeignore").is_file()
    pkg = json.loads((ROOT / "editors" / "vscode" / "package.json").read_text(encoding="utf-8"))
    assert pkg["contributes"]["configuration"]["properties"]["skylang.useNativeLsp"]["default"] is True


def test_release_workflow_configures_pypi_crates_and_vsce():
    wf = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "id-token: write" in wf
    assert "pypa/gh-action-pypi-publish@release/v1" in wf
    assert "cargo publish --manifest-path rust/Cargo.toml -p skylang-e3" in wf
    assert "cargo publish --manifest-path rust/Cargo.toml -p skylang-core" in wf
    assert "cargo publish --manifest-path rust/Cargo.toml -p skylang-wasm" in wf
    assert "@vscode/vsce publish" in wf
    assert "check_release_versions.py" in wf
    assert "build-static-binaries:" in wf
    assert "ENABLE_PYPI_PUBLISH" in wf
    assert wf.count("SHA256SUMS.txt") >= 2
