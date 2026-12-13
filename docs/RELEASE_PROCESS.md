# SkyLang Release Process

All package targets share a single synchronized version tracked across Python, Rust, VS Code, Academy, and Studio manifests and checked by [`tooling/check_release_versions.py`](../tooling/check_release_versions.py).

## Package Targets

| Target | Registry / Channel | Authentication Mechanism |
|---|---|---|
| Python (`skylang`) | PyPI | OIDC Trusted Publishing (`id-token: write`, GitHub environment `pypi`) |
| Rust (`skylang-e3`, `skylang-core`, `skylang-wasm`) | crates.io | `CARGO_REGISTRY_TOKEN` in GitHub environment `crates-io` |
| VS Code (`skylang-vscode`) | VS Code Marketplace | `VSCE_PAT` in GitHub environment `vscode-marketplace` |
| Release archives | GitHub Releases | `GITHUB_TOKEN` (`contents: write`) |

## Continuous Verification (Every PR & `main` Push)

[`.github/workflows/ci.yml`](../.github/workflows/ci.yml) verifies all packaging paths continuously:

1. `rust-native`: `cargo publish --dry-run --manifest-path rust/Cargo.toml --workspace`
2. `loom-and-compiler`: `python -m build --outdir /tmp/skylang-dist` and `tests/test_release_packaging.py`
3. `typescript-and-behavioral`: `npx --yes @vscode/vsce package` in `editors/vscode`

## Cutting a Release

1. Update version numbers in `pyproject.toml`, `src/skylang/__init__.py`, `rust/Cargo.toml`, `rust/crates/skylang-{core,wasm}/Cargo.toml`, `editors/vscode/package.json`, `academy/package.json`, and `studio/package.json`.
2. Run `python tooling/check_release_versions.py` and `pytest tests/test_release_packaging.py`.
3. Move `[Unreleased]` notes into the dated release section in [`CHANGELOG.md`](../CHANGELOG.md) and merge via PR to `main`.
4. Tag and push `vX.Y.Z` to trigger [`.github/workflows/release.yml`](../.github/workflows/release.yml).

If `CARGO_REGISTRY_TOKEN` or `VSCE_PAT` is not yet configured in the corresponding GitHub environment, those upload jobs log a clear notice while still publishing PyPI OIDC and GitHub Release artifacts.
