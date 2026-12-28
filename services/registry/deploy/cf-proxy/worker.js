const ALLOWED_EXACT_ORIGINS = new Set([
  "https://skylang.dev",
  "https://learn.skylang.dev",
]);

function isAllowedOrigin(origin) {
  if (!origin) return false;
  if (ALLOWED_EXACT_ORIGINS.has(origin)) return true;
  if (/^https:\/\/[a-z0-9-]+\.skyscraper-cloud-demo\.pages\.dev$/i.test(origin)) {
    return true;
  }
  if (/^https:\/\/[a-z0-9-]+\.skylang-academy\.pages\.dev$/i.test(origin)) {
    return true;
  }
  if (/^http:\/\/(?:localhost|127\.0\.0\.1)(?::\d+)?$/i.test(origin)) {
    return true;
  }
  return false;
}

function corsHeadersFor(request, methodForPolicy) {
  const origin = request.headers.get("origin");
  const hdrs = new Headers();
  hdrs.set("vary", "Origin");
  if (methodForPolicy === "GET" || methodForPolicy === "HEAD") {
    hdrs.set("access-control-allow-origin", isAllowedOrigin(origin) ? origin : "*");
  } else if (isAllowedOrigin(origin)) {
    hdrs.set("access-control-allow-origin", origin);
  }
  hdrs.set("access-control-allow-methods", "GET, POST, OPTIONS");
  hdrs.set(
    "access-control-allow-headers",
    "Content-Type, Authorization, Idempotency-Key"
  );
  hdrs.set("access-control-max-age", "86400");
  return hdrs;
}

function applyCors(respHeaders, request, methodForPolicy) {
  const merged = new Headers(respHeaders);
  const cors = corsHeadersFor(request, methodForPolicy);
  cors.forEach((v, k) => merged.set(k, v));
  return merged;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "OPTIONS") {
      return new Response(null, {
        status: 204,
        headers: corsHeadersFor(request, "POST"),
      });
    }

    if (request.method === "GET" && url.pathname === "/") {
      const headers = applyCors(
        { "content-type": "application/json; charset=utf-8" },
        request,
        "GET"
      );
      return new Response(
        JSON.stringify(
          {
            ok: true,
            service: "SkyLangRegistry",
            target: "rust-axum",
            fabric: "CertVerifier",
            certVerifier: "skylang-e3 (strict no-oracle, source-bound)",
            endpoints: [
              "/livez",
              "/readyz",
              "/metrics",
              "/api/health",
              "/api/openapi.json",
              "/api/workflows/verifyAndPublish",
              "/api/sharepublicsnippet",
              "/api/getsnippet",
              "/api/listpublishedreleases",
              "/api/listreleaseattestations",
            ],
            repo: "https://github.com/connerkup/skylang",
          },
          null,
          2
        ),
        {
          status: 200,
          headers,
        }
      );
    }

    const upstreamBase = env.UPSTREAM_ORIGIN;
    if (!upstreamBase) {
      return new Response(
        JSON.stringify({ ok: false, error: "UPSTREAM_ORIGIN not configured" }),
        {
          status: 503,
          headers: applyCors(
            { "content-type": "application/json; charset=utf-8" },
            request,
            request.method
          ),
        }
      );
    }

    const upstreamUrl = new URL(url.pathname + url.search, upstreamBase);
    const reqHeaders = new Headers(request.headers);
    reqHeaders.set("host", upstreamUrl.host);
    reqHeaders.set("x-forwarded-host", url.host);
    reqHeaders.set("x-forwarded-proto", url.protocol.replace(":", ""));

    const init = {
      method: request.method,
      headers: reqHeaders,
      redirect: "manual",
    };

    if (request.method !== "GET" && request.method !== "HEAD") {
      if (url.pathname.toLowerCase() === "/api/sharepublicsnippet") {
        const buf = await request.arrayBuffer();
        if (buf.byteLength > 32768) {
          return new Response(
            JSON.stringify({ ok: false, error: "SNIPPET_TOO_LARGE" }),
            {
              status: 413,
              headers: applyCors(
                { "content-type": "application/json; charset=utf-8" },
                request,
                "POST"
              ),
            }
          );
        }
        init.body = buf;
      } else {
        init.body = request.body;
      }
    }

    const upstreamResp = await fetch(upstreamUrl.toString(), init);
    return new Response(upstreamResp.body, {
      status: upstreamResp.status,
      statusText: upstreamResp.statusText,
      headers: applyCors(upstreamResp.headers, request, request.method),
    });
  },
};
