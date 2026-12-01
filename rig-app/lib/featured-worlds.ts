import { proxy } from "./pipeline-proxy";

type FeaturedWorld = {
  id: string;
  title: string;
  creator_name: string;
  published_at: string;
  asset_base: string;
};

async function catalog(): Promise<FeaturedWorld[]> {
  const source = process.env.RIG_EXPLORE_CATALOG_URL;
  if (!source) return [];
  const url = new URL(source);
  if (url.protocol !== "https:" || !url.hostname.endsWith(".public.blob.vercel-storage.com"))
    throw new Error("Invalid Explore catalog host");
  const response = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(8000) });
  if (!response.ok) throw new Error("Explore catalog unavailable");
  const data = await response.json();
  if (!Array.isArray(data.worlds)) throw new Error("Invalid Explore catalog");
  return data.worlds.filter((world: FeaturedWorld) => {
    const base = new URL(world.asset_base);
    return /^[a-z0-9-]+$/.test(world.id) && base.origin === url.origin &&
      base.pathname.startsWith("/launch-v1/") && base.pathname.endsWith("/");
  });
}

// Editorial examples use published cloud assets. User worlds retain the pipeline's
// publication and ownership checks; private jobs never enter this catalog.
export async function featuredResponse(request: Request, path: string[]): Promise<Response | null> {
  if (path[0] !== "explore" || !["GET", "HEAD"].includes(request.method) ||
      !process.env.RIG_EXPLORE_CATALOG_URL) return null;
  const worlds = await catalog();
  if (path.length === 1) {
    const offset = Number(new URL(request.url).searchParams.get("offset") || 0);
    if (!Number.isSafeInteger(offset) || offset < 0)
      return Response.json({ detail: "Invalid offset" }, { status: 400 });
    const upstream = await proxy(request, path);
    if (!upstream.ok && offset > 0) return upstream;
    const community = upstream.ok ? await upstream.json() : { worlds: [], next_offset: null };
    return Response.json({
      ...community,
      worlds: [...(offset === 0 ? worlds.map(({ asset_base: _, ...world }) => world) : []), ...community.worlds],
    });
  }
  const world = worlds.find(world => world.id === path[1]);
  if (!world) return null;
  if (path.length === 2) {
    const { asset_base: _, ...metadata } = world;
    return Response.json(metadata);
  }
  if (path[2] !== "assets" || path.length < 4 ||
      path.slice(3).some(part => !part || part === "." || part === ".." || /[\\/]/.test(part)))
    return new Response("Not found", { status: 404 });
  const asset = path.slice(3).map(encodeURIComponent).join("/");
  const url = new URL(asset, world.asset_base);
  if (asset === "replay/index.html" || asset === "replay/credits.html") {
    const response = await fetch(url, { signal: AbortSignal.timeout(8000) });
    if (!response.ok) return new Response("Replay unavailable", { status: 502 });
    // Keep the document same-origin for shadcn replay controls, while scripts,
    // splats, and meshes load directly from the public asset host.
    const html = (await response.text()).replace("<head>", `<head><base href="${world.asset_base}replay/">`);
    return new Response(request.method === "HEAD" ? null : html, {
      headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "public, max-age=300", "X-Content-Type-Options": "nosniff" },
    });
  }
  return Response.redirect(url, 307);
}
