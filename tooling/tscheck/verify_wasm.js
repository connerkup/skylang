const fs = require('fs');
const { init } = require('z3-solver');

async function main() {
  const args = process.argv.slice(2);
  if (args.length === 0) {
    console.error('Usage: node verify_wasm.js <smt2_file_path>');
    process.exit(1);
  }

  const filePath = args[0];
  if (!fs.existsSync(filePath)) {
    console.error(`Error: File not found: ${filePath}`);
    process.exit(1);
  }

  const query = fs.readFileSync(filePath, 'utf-8');

  try {
    // Initialize the Z3 WebAssembly module context
    const z3Module = await init();
    const z3Context = z3Module.Z3;

    // Create a Z3 config and context pointer
    const config = z3Context.mk_config();
    const ctx = z3Context.mk_context(config);

    // Evaluate the SMT2 string directly in the WASM environment
    const result = await z3Context.eval_smtlib2_string(ctx, query);

    // Print the output of evaluating SMT-LIB commands (sat/unsat, proof, model)
    console.log(result);

    // Cleanup pointers
    z3Context.del_context(ctx);
    z3Context.del_config(config);

    process.exit(0);
  } catch (error) {
    console.error('Z3 WASM Execution Error:', error);
    process.exit(1);
  }
}

main();
