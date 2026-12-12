# SkyLang VS Code Extension (`skylang-vscode`)

Provides syntax highlighting for Loom (`.lx`) and Forge (`.z`) plus live deterministic diagnostics, hover proof tiers, go-to-definition, document symbols, and completions via `skylang lsp`.

## Usage

1. Ensure `skylang` is installed on your `PATH` (or configure `skylang.executablePath`).
2. Install dependencies and compile the extension client:
   ```bash
   cd editors/vscode
   npm install
   npm run compile
   ```
3. Launch VS Code Extension Development Host (`F5`) or package with `vsce package`.
