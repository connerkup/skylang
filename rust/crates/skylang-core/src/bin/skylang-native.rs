use std::env;
use std::process;

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    process::exit(skylang_core::cli::run_cli(&args));
}
