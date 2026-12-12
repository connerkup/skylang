# Security Policy

## Supported Versions

Security fixes are provided for the latest minor release line (`1.3.x`).

## Reporting a Vulnerability

Please report security vulnerabilities privately through GitHub Security Advisories at:

https://github.com/connerkup/skylang/security/advisories/new

Do not open public GitHub issues for suspected soundness bugs, certificate-forgery bypasses, sandbox escapes, or credential handling issues.

## Trusted Computing Base (TCB) Scope

- **In TCB (`skylang-e3`, `kernel_e3/certificate.py`, Contract IR source binding):** Any soundness bug where an invalid or unbound proof certificate is accepted under `--strict-no-oracle` / `--require-e3` is high priority.
- **Compiler & Emitters (`src/skylang/loom/`, `forge/`, `clay/`, `skylang-core`, `skylang-wasm`):** Falsification bypasses (`LXV001`, `LZF001`, `LXE303`), unsafe SQL/TypeScript emission, or Wasm fuel/memory boundary escapes.
- **Non-TCB Surfaces (`studio/`, `academy/`):** Local workbench and browser IDE bugs are triaged on a standard security basis.
