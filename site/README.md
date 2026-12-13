# SkyLang Landing Site (`https://skylang.dev`)

Static landing page for [`https://skylang.dev`](https://skylang.dev) aligned with the public repository [`connerkup/skylang`](https://github.com/connerkup/skylang) and interactive IDE [`https://learn.skylang.dev`](https://learn.skylang.dev).

## Local Preview

```bash
python -m http.server -d site 4174
```

## Deploy (Cloudflare Pages, only when requested)

```bash
npx wrangler pages deploy site --project-name <pages-project>
```
