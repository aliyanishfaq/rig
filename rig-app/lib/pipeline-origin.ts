/** The upstream is configuration, never a user-supplied URL. */
export function pipelineOrigin() {
  const base = new URL(process.env.RIG_API_URL || "http://127.0.0.1:8008");
  const loopback = ["127.0.0.1", "localhost", "[::1]"].includes(base.hostname);
  if (base.username || base.password || base.search || base.hash || base.pathname !== "/")
    throw new Error("RIG_API_URL must be an origin without credentials, query or path.");
  if (loopback && base.protocol === "http:") return base;
  if (base.protocol !== "https:" || (process.env.RIG_AUTH_MODE || "local") === "local")
    throw new Error("A remote Rig API requires HTTPS and authenticated mode.");
  return base;
}
