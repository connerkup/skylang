# SkyLang Release Process

All package targets share a single synchronized version tracked across 11 Python, Rust, VS Code, Academy, Studio, Homebrew, and `npx` manifests and checked by [`tooling/check_release_versions.py`](../tooling/check_release_versions.py).

## Package Targets

| Target | Registry / Channel | Authentication Mechanism |
|---|---|---|
| Static `skylang` binaries (`linux-x86_64-musl`, `darwin-arm64`, `windows-x86_64`) | GitHub Releases | `GITHUB_TOKEN` (`contents: write`) |
| Native toolchain bundle (`skylang-native-linux-x86_64.tar.gz`) + checksums (`SHA256SUMS.txt`) | GitHub Releases | `GITHUB_TOKEN` (`contents: write`) |
| Homebrew formula (`packaging/homebrew/skylang.rb`) & `npx` launcher (`packaging/npx/package.json`) | Repo / Release archives | Synchronized by `tooling/check_release_versions.py` |
| Python (`skylang`, optional legacy reference oracle) | PyPI | OIDC Trusted Publishing (`id-token: write`, GitHub environment `pypi`, gated on `vars.ENABLE_PYPI_PUBLISH == 'true'`) |
| Rust (`skylang-e3`, `skylang-core`, `skylang-wasm`) | crates.io | `CARGO_REGISTRY_TOKEN` in GitHub environment `crates-io` |
| VS Code (`skylang-vscode`) | VS Code Marketplace | `VSCE_PAT` in GitHub environment `vscode-marketplace` |

## Continuous Verification (Every PR & `main` Push)

[`.github/workflows/ci.yml`](../.github/workflows/ci.yml) verifies all packaging paths continuously:

1. `rust-native`: `cargo publish --dry-run --manifest-path rust/Cargo.toml --workspace`
2. `zero-python-clean-machine`: static musl binary tested end to end inside Alpine 3.20 with no Python installed
3. `loom-and-compiler`: `python -m build --outdir /tmp/skylang-dist` and `tests/test_release_packaging.py`
4. `typescript-and-behavioral`: `npx --yes @vscode/vsce package` in `editors/vscode`

## Cutting a Release

1. Update version numbers in all 11 manifests: `pyproject.toml`, `src/skylang/__init__.py`, `rust/Cargo.toml`, `rust/crates/skylang-core/Cargo.toml`, `rust/crates/skylang-wasm/Cargo.toml` (2 dependency pins), `editors/vscode/package.json`, `academy/package.json`, `studio/package.json`, `packaging/homebrew/skylang.rb`, and `packaging/npx/package.json`. Run `cargo test --manifest-path rust/Cargo.toml --workspace` to refresh `rust/Cargo.lock`.
2. Run `python tooling/check_release_versions.py --tag vX.Y.Z` and `pytest tests/test_release_packaging.py`.
3. Write `docs/VX_Y_RELEASE_NOTES.md`, move `[Unreleased]` notes into the dated release section in [`CHANGELOG.md`](../CHANGELOG.md), and merge via PR to `main`.
4. Run a workflow dry-run (`gh workflow run release.yml --ref main -f dry_run=true`) and confirm `build-and-verify` and all three `build-static-binaries` OS targets pass.
5. Tag and push `vX.Y.Z` to trigger [`.github/workflows/release.yml`](../.github/workflows/release.yml). `github-release` recomputes `SHA256SUMS.txt` across all downloaded archives and attaches `docs/VX_Y_RELEASE_NOTES.md` when present.

If `CARGO_REGISTRY_TOKEN` or `VSCE_PAT` is not yet configured in the corresponding GitHub environment, those upload jobs log a clear notice while still publishing GitHub Release artifacts. PyPI upload stays skipped until maintainer configures Trusted Publishing (issue `#73`) and sets repository variable `ENABLE_PYPI_PUBLISH=true`.
