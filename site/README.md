# SkyLang Landing Site (`https://skylang.dev`)

Static landing page and live Rust/Wasm prover playground for [`https://skylang.dev`](https://skylang.dev) aligned with [`connerkup/skylang`](https://github.com/connerkup/skylang) and [`https://learn.skylang.dev`](https://learn.skylang.dev).

## Sync Wasm & Local Preview

```bash
cargo build --release --target wasm32-unknown-unknown --manifest-path rust/Cargo.toml -p skylang-wasm
cp rust/target/wasm32-unknown-unknown/release/skylang_wasm.wasm site/skylang_wasm.wasm
python -m http.server -d site 4174
```

## Deploy (Cloudflare Pages, personal account)

```bash
npx wrangler pages deploy site --project-name skyscraper-cloud-demo --branch main
```
