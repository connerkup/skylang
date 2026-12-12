"""Curriculum & Sandbox end-to-end verification against `skylang_wasm.wasm` (`v1.2-2`)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUST_MANIFEST = ROOT / "rust" / "Cargo.toml"
WASM_PATH = ROOT / "rust" / "target" / "wasm32-unknown-unknown" / "release" / "skylang_wasm.wasm"
ACADEMY_DIR = ROOT / "academy"
CURRICULUM_TS = ACADEMY_DIR / "src" / "curriculum.ts"
FORGE_CLAY_TS = ACADEMY_DIR / "src" / "forgeClayTemplates.ts"
EDITOR_INDENT_TS = ACADEMY_DIR / "src" / "editorIndent.ts"
TSC_JS = ACADEMY_DIR / "node_modules" / "typescript" / "bin" / "tsc"


def _ensure_wasm() -> Path:
    if not WASM_PATH.is_file():
        proc = subprocess.run(
            [
                "cargo",
                "build",
                "--release",
                "--target",
                "wasm32-unknown-unknown",
                "--manifest-path",
                str(RUST_MANIFEST),
                "-p",
                "skylang-wasm",
            ],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
    assert WASM_PATH.is_file()
    return WASM_PATH


def test_academy_curriculum_and_sandbox_against_wasm(tmp_path: Path):
    assert CURRICULUM_TS.is_file()
    assert FORGE_CLAY_TS.is_file()
    assert EDITOR_INDENT_TS.is_file()
    assert TSC_JS.is_file(), f"Run `npm --prefix academy install` first ({TSC_JS} missing)"
    wasm_path = _ensure_wasm()
    node = shutil.which("node")
    assert node is not None, "node executable is required"

    compiled_dir = tmp_path / "compiled"
    compiled_dir.mkdir(parents=True, exist_ok=True)
    tsc_proc = subprocess.run(
        [
            node,
            str(TSC_JS),
            str(CURRICULUM_TS),
            str(FORGE_CLAY_TS),
            str(EDITOR_INDENT_TS),
            "--outDir",
            str(compiled_dir),
            "--module",
            "esnext",
            "--target",
            "es2022",
            "--moduleResolution",
            "bundler",
            "--skipLibCheck",
        ],
        capture_output=True,
        text=True,
    )
    assert tsc_proc.returncode == 0, tsc_proc.stderr + tsc_proc.stdout
    (compiled_dir / "package.json").write_text('{"type":"module"}\n', encoding="utf-8")

    curriculum_js = (compiled_dir / "curriculum.js").resolve().as_uri()
    forge_clay_js = (compiled_dir / "forgeClayTemplates.js").resolve().as_uri()
    editor_indent_js = (compiled_dir / "editorIndent.js").resolve().as_uri()
    runner = tmp_path / "verify_curriculum.mjs"
    runner.write_text(
        f"""
import fs from "node:fs";
import assert from "node:assert/strict";
import {{ LESSONS, SANDBOX_TEMPLATES }} from {json.dumps(curriculum_js)};
import {{ FORGE_TEMPLATES, CLAY_TEMPLATES }} from {json.dumps(forge_clay_js)};
import {{ computeIndentEdit }} from {json.dumps(editor_indent_js)};

const bytes = fs.readFileSync({json.dumps(wasm_path.resolve().as_posix())});
const {{ instance }} = await WebAssembly.instantiate(bytes, {{}});
const exp = instance.exports;
const mem = () => new Uint8Array(exp.memory.buffer);
const dec = new TextDecoder();
const enc = new TextEncoder();

function callStr(fn, text) {{
  const buf = enc.encode(text);
  const ptr = exp.wasm_alloc(buf.length);
  mem().set(buf, ptr);
  const packed = BigInt(fn(ptr, buf.length));
  exp.wasm_dealloc(ptr, buf.length);
  const outPtr = Number(packed >> 32n);
  const outLen = Number(packed & 0xffffffffn);
  const out = dec.decode(mem().slice(outPtr, outPtr + outLen));
  exp.wasm_dealloc(outPtr, outLen);
  return JSON.parse(out);
}}

assert.equal(LESSONS.length, 22, `Expected 22 lessons, got ${{LESSONS.length}}`);
assert.equal(SANDBOX_TEMPLATES.length, 6, `Expected 6 Loom templates, got ${{SANDBOX_TEMPLATES.length}}`);
assert.equal(FORGE_TEMPLATES.length, 4, `Expected 4 Forge templates, got ${{FORGE_TEMPLATES.length}}`);
assert.equal(CLAY_TEMPLATES.length, 3, `Expected 3 Clay templates, got ${{CLAY_TEMPLATES.length}}`);

const EMPTY_LOOM = {{
  passed: false,
  halted: false,
  obligations_count: 0,
  diagnostics: [],
  symbols: [],
  emitted_sql: "",
  emitted_ts: "",
  elapsed_ms: 0,
}};

const failures = [];
for (const lesson of LESSONS) {{
  const lang = lesson.lang ?? "loom";
  if (lang === "forge") {{
    const sol = callStr(exp.wasm_analyze_forge, lesson.solutionCode);
    if (!sol.passed) {{
      failures.push(`Lesson ${{lesson.id}} (forge) solution failed: ${{JSON.stringify(sol.diagnostics)}}`);
      continue;
    }}
    const ctx = {{ tamperTested: true, liveRunTested: true, forge: sol, clay: null }};
    for (const chk of lesson.checks) {{
      if (!chk.evaluate(EMPTY_LOOM, lesson.solutionCode, ctx)) {{
        failures.push(`Lesson ${{lesson.id}} check '${{chk.id}}' (${{chk.label}}) returned false on solutionCode`);
      }}
    }}
    if (lesson.expectStarterFail) {{
      const starter = callStr(exp.wasm_analyze_forge, lesson.starterCode);
      if (starter.passed) {{
        failures.push(`Lesson ${{lesson.id}} (forge) has expectStarterFail=true but starterCode passed!`);
      }}
    }}
  }} else if (lang === "clay") {{
    const sol = callStr(exp.wasm_analyze_clay, lesson.solutionCode);
    if (!sol.passed) {{
      failures.push(`Lesson ${{lesson.id}} (clay) solution failed: ${{JSON.stringify(sol.diagnostics)}}`);
      continue;
    }}
    const ctx = {{ tamperTested: true, liveRunTested: true, forge: null, clay: sol }};
    for (const chk of lesson.checks) {{
      if (!chk.evaluate(EMPTY_LOOM, lesson.solutionCode, ctx)) {{
        failures.push(`Lesson ${{lesson.id}} check '${{chk.id}}' (${{chk.label}}) returned false on solutionCode`);
      }}
    }}
  }} else {{
    const sol = callStr(exp.wasm_analyze, lesson.solutionCode);
    if (!sol.passed) {{
      failures.push(`Lesson ${{lesson.id}} solution failed analysis: ${{JSON.stringify(sol.diagnostics)}}`);
      continue;
    }}
    if (!sol.cert_verification || !sol.cert_verification.ok) {{
      failures.push(`Lesson ${{lesson.id}} cert_verification failed: ${{JSON.stringify(sol.cert_verification)}}`);
    }}
    const ctx = {{ tamperTested: true, liveRunTested: true }};
    for (const chk of lesson.checks) {{
      const ok = chk.evaluate(sol, lesson.solutionCode, ctx);
      if (!ok) {{
        failures.push(`Lesson ${{lesson.id}} check '${{chk.id}}' (${{chk.label}}) returned false on solutionCode`);
      }}
    }}
    if (lesson.expectStarterFail) {{
      const starter = callStr(exp.wasm_analyze, lesson.starterCode);
      if (starter.passed) {{
        failures.push(`Lesson ${{lesson.id}} has expectStarterFail=true but starterCode passed!`);
      }}
    }}
  }}
}}

for (const tpl of SANDBOX_TEMPLATES) {{
  const res = callStr(exp.wasm_analyze, tpl.code);
  if (!res.passed) {{
    failures.push(`Sandbox template ${{tpl.id}} failed analysis: ${{JSON.stringify(res.diagnostics)}}`);
  }}
  if (!res.cert_verification || !res.cert_verification.ok) {{
    failures.push(`Sandbox template ${{tpl.id}} cert_verification failed: ${{JSON.stringify(res.cert_verification)}}`);
  }}
}}

for (const tpl of FORGE_TEMPLATES) {{
  const res = callStr(exp.wasm_analyze_forge, tpl.code);
  if (tpl.id === "buggy-div") {{
    if (res.passed || !res.diagnostics.some((d) => d.code === "LZF001")) {{
      failures.push(`Forge buggy-div expected LZF001 fail-closed: ${{JSON.stringify(res)}}`);
    }}
  }} else if (!res.passed) {{
    failures.push(`Forge template ${{tpl.id}} failed analysis: ${{JSON.stringify(res.diagnostics)}}`);
  }}
}}

for (const tpl of CLAY_TEMPLATES) {{
  const res = callStr(exp.wasm_analyze_clay, tpl.code);
  if (!res.passed) {{
    failures.push(`Clay template ${{tpl.id}} failed analysis: ${{JSON.stringify(res.diagnostics)}}`);
  }}
}}

const helloLesson = LESSONS.find((l) => l.id === "0-1-hello-world");
assert(helloLesson, "missing 0-1-hello-world lesson");
const helloSeed = callStr(exp.wasm_seed_state, helloLesson.solutionCode);
assert(helloSeed.ok && helloSeed.tables?.Greeting?.length, `0-1-hello-world seed failed: ${{JSON.stringify(helloSeed)}}`);
const helloRun = callStr(exp.wasm_execute, JSON.stringify({{
  source: helloLesson.solutionCode,
  contract: "SayHello",
  state: helloSeed.tables,
  args: {{ id: helloSeed.tables.Greeting[0].id, text: "Hello, SkyLang!" }},
}}));
assert(helloRun.ok && helloRun.state?.Greeting?.[0]?.message === "Hello, SkyLang!", `SayHello run failed: ${{JSON.stringify(helloRun)}}`);

// Verify editor auto-indentation rules
const e1 = computeIndentEdit("system HelloWorld:", 18, 18, "Enter", false);
assert.deepEqual(e1, {{ nextValue: "system HelloWorld:\\n  ", selectionStart: 21, selectionEnd: 21 }});
const e2 = computeIndentEdit("  entity Greeting:", 18, 18, "Enter", false);
assert.deepEqual(e2, {{ nextValue: "  entity Greeting:\\n    ", selectionStart: 23, selectionEnd: 23 }});
const e3 = computeIndentEdit("    message: String", 19, 19, "Enter", false);
assert.deepEqual(e3, {{ nextValue: "    message: String\\n    ", selectionStart: 24, selectionEnd: 24 }});
const e4 = computeIndentEdit("  if (x == 1): # comment", 24, 24, "Enter", false);
assert.deepEqual(e4, {{ nextValue: "  if (x == 1): # comment\\n    ", selectionStart: 29, selectionEnd: 29 }});
const e5 = computeIndentEdit("fn main() {{}}", 11, 11, "Enter", false);
assert.deepEqual(e5, {{ nextValue: "fn main() {{\\n  \\n}}", selectionStart: 14, selectionEnd: 14 }});
const e6 = computeIndentEdit("    author: String", 18, 18, "Tab", true);
assert.deepEqual(e6, {{ nextValue: "  author: String", selectionStart: 16, selectionEnd: 16 }});
const e7 = computeIndentEdit("    ", 4, 4, "Backspace", false);
assert.deepEqual(e7, {{ nextValue: "  ", selectionStart: 2, selectionEnd: 2 }});
assert.equal(computeIndentEdit("  x", 3, 3, "Backspace", false), null);

if (failures.length > 0) {{
  console.error(failures.join("\\n"));
  process.exit(1);
}}
console.log(JSON.stringify({{
  lessons: LESSONS.length,
  templates: SANDBOX_TEMPLATES.length,
  forge_templates: FORGE_TEMPLATES.length,
  clay_templates: CLAY_TEMPLATES.length,
  status: "ok",
}}));
""",
        encoding="utf-8",
    )

    proc = subprocess.run([node, str(runner)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    data = json.loads(proc.stdout.strip())
    assert data == {
        "lessons": 22,
        "templates": 6,
        "forge_templates": 4,
        "clay_templates": 3,
        "status": "ok",
    }
