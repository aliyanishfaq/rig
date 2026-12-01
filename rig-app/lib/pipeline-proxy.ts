import { pipelineOrigin } from "./pipeline-origin";
// Forward only to the operator-configured local or HTTPS backend.
export async function proxy(
  request: Request,
  path: string[],
  accessToken?: string,
) {
  // Next may normalize request.url to localhost even when the browser uses
  // 127.0.0.1. Validate the actual Host, never a forwarded host from the client.
  const requestUrl = new URL(request.url);
  const host = request.headers.get("host") || requestUrl.host;
  const publicUrl = new URL(`${requestUrl.protocol}//${host}`);
  const publicRead = path[0] === "explore" && ["GET", "HEAD"].includes(request.method);
  const mode = process.env.RIG_AUTH_MODE || "local";
  const authenticatedMode = mode !== "local";
  const expectedSite = process.env.RIG_SITE_URL;
  if (
    authenticatedMode
      ? !expectedSite || publicUrl.host !== new URL(expectedSite).host
      : !["127.0.0.1", "localhost", "[::1]"].includes(publicUrl.hostname)
  ) {
    return Response.json(
      { detail: "Rig is a local application." },
      { status: 403 },
    );
  }
  const origin = authenticatedMode ? new URL(expectedSite!).origin : publicUrl.origin;
  if (
    !["GET", "HEAD"].includes(request.method) &&
    request.headers.get("origin") !== origin
  ) {
    return Response.json(
      { detail: "Cross-origin writes are not allowed." },
      { status: 403 },
    );
  }
  if (
    !["jobs", "health", "explore", "upload-target"].includes(path[0]) || (path[0] === "explore" && !publicRead) ||
    path.some((p) => p === ".." || p === "." || /[\\/]/.test(p))
  ) {
    return new Response("Not found", { status: 404 });
  }
  const base = pipelineOrigin();
  const headers = new Headers();
  for (const key of [
    "content-type",
    "content-length",
    "idempotency-key",
    "range",
    "if-range",
  ]) {
    const value = request.headers.get(key);
    if (value) headers.set(key, value);
  }
  headers.set("origin", base.origin);
  headers.set("x-rig-auth-mode", mode);
  if (authenticatedMode && !publicRead) {
    if (!accessToken)
      return Response.json(
        { detail: "Sign in to continue." },
        { status: 401 },
      );
    headers.set("authorization", `Bearer ${accessToken}`);
  }
  try {
    if (authenticatedMode && !publicRead) {
      const readiness = await fetch(`${base.origin}/health/live`, { cache: 'no-store', signal: request.signal });
      if (!readiness.ok || (await readiness.json()).auth_mode !== mode) {
        return Response.json({detail:'The API must enable matching authentication before this app can access it.'}, {status:503});
      }
    }
    if (path.length === 1 && path[0] === "upload-target") {
      if (request.method !== "POST") return new Response(null, {status:405});
      return Response.json(base.protocol === "https:"
        ? {url: `${base.origin}/jobs`, authorization: `Bearer ${accessToken}`}
        : {url: "/api/pipeline/jobs"}, {headers:{"Cache-Control":"private, no-store"}});
    }
    if (base.protocol === "https:" && request.method === "POST" && path.length === 1 && path[0] === "jobs") {
      return Response.json({detail:"Upload videos directly to the authenticated upload target."}, {status:413});
    }
    const upstream = await fetch(
      `${base.origin}/${path.map(encodeURIComponent).join("/")}${new URL(request.url).pathname.endsWith("/") ? "/" : ""}${new URL(request.url).search}`,
      {
        method: request.method,
        headers,
        body: ["GET", "HEAD"].includes(request.method)
          ? undefined
          : request.body,
        duplex: "half",
        cache: "no-store",
        signal: request.signal,
        redirect: "manual",
      } as RequestInit & { duplex: string },
    );
    const outgoing = new Headers();
    for (const key of [
      "content-type",
      "content-length",
      "content-range",
      "accept-ranges",
      "etag",
      "last-modified",
    ]) {
      const value = upstream.headers.get(key);
      if (value) outgoing.set(key, value);
    }
    // Preserve relative asset resolution in self-contained replay pages.
    const location = upstream.headers.get("location");
    if (location)
      outgoing.set(
        "location",
        "/api/pipeline" + new URL(location, base).pathname,
      );
    outgoing.set("cache-control", "no-store");
    outgoing.set("x-content-type-options", "nosniff");
    return new Response(upstream.body, {
      status: upstream.status,
      headers: outgoing,
    });
  } catch {
    return Response.json(
      {
        detail:
          "The processing service is unavailable. Start the Rig pipeline and try again.",
      },
      { status: 502 },
    );
  }
}
