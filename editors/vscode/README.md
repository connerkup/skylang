# SkyLang VS Code Extension (`skylang-vscode`)

Provides syntax highlighting for Loom (`.lx`) and Forge (`.z`) plus live deterministic diagnostics, hover proof tiers, go-to-definition, document symbols, and completions via `skylang lsp`.

## Usage

1. Install the zero-Python static `skylang` binary from GitHub Releases, Homebrew (`packaging/homebrew/skylang.rb`), or `cargo install`, and ensure it is on your `PATH` (or configure `skylang.executablePath`).
2. `skylang.useNativeLsp` defaults to `true` in `v1.8.0`, running the zero-dependency Rust LSP server out of the box. Set it to `false` only if you want to use the legacy Python LSP.
3. Install dependencies and compile the extension client:
   ```bash
   cd editors/vscode
   npm install
   npm run compile
   ```
4. Launch VS Code Extension Development Host (`F5`) or package with `vsce package`.
