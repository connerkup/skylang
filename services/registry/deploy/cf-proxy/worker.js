export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "GET" && url.pathname === "/") {
      return new Response(
        JSON.stringify(
          {
            ok: true,
            service: "SkyLangRegistry",
            target: "rust-axum",
            fabric: "CertVerifier",
            endpoints: [
              "/livez",
              "/readyz",
              "/metrics",
              "/api/health",
              "/api/openapi.json",
              "/api/workflows/verifyandpublish",
            ],
            repo: "https://github.com/connerkup/skylang",
          },
          null,
          2
        ),
        {
          status: 200,
          headers: {
            "content-type": "application/json; charset=utf-8",
            "access-control-allow-origin": "*",
          },
        }
      );
    }

    const upstreamBase = env.UPSTREAM_ORIGIN;
    if (!upstreamBase) {
      return new Response(
        JSON.stringify({ ok: false, error: "UPSTREAM_ORIGIN not configured" }),
        {
          status: 503,
          headers: { "content-type": "application/json; charset=utf-8" },
        }
      );
    }

    const upstreamUrl = new URL(url.pathname + url.search, upstreamBase);
    const headers = new Headers(request.headers);
    headers.set("host", upstreamUrl.host);
    headers.set("x-forwarded-host", url.host);
    headers.set("x-forwarded-proto", url.protocol.replace(":", ""));

    const init = {
      method: request.method,
      headers,
      redirect: "manual",
    };
    if (request.method !== "GET" && request.method !== "HEAD") {
      init.body = request.body;
    }

    const upstreamResp = await fetch(upstreamUrl.toString(), init);
    return new Response(upstreamResp.body, {
      status: upstreamResp.status,
      statusText: upstreamResp.statusText,
      headers: upstreamResp.headers,
    });
  },
};
