import test from "node:test";
import assert from "node:assert/strict";
import { featuredResponse } from "../lib/featured-worlds";

const origin = "https://example.public.blob.vercel-storage.com";
const world = { id: "night-turn", title: "Night turn", creator_name: "Rig", published_at: "2026-12-01", asset_base: `${origin}/launch-v1/night-turn/` };

test("published examples remain available when the processing API is offline", async t => {
  const old = process.env.RIG_EXPLORE_CATALOG_URL;
  process.env.RIG_EXPLORE_CATALOG_URL = `${origin}/launch-v1/catalog.json`;
  t.after(() => { if (old === undefined) delete process.env.RIG_EXPLORE_CATALOG_URL; else process.env.RIG_EXPLORE_CATALOG_URL = old; });
  t.mock.method(globalThis, "fetch", async (url: string | URL) => {
    if (String(url).endsWith("catalog.json")) return Response.json({ worlds: [world] });
    throw new Error("offline");
  });
  const response = await featuredResponse(new Request("http://localhost:3000/api/pipeline/explore"), ["explore"]);
  assert.equal(response?.status, 200);
  const feed = await response!.json();
  assert.equal(feed.worlds[0].id, "night-turn");
  assert.equal(feed.worlds[0].asset_base, undefined);
  assert.equal(feed.next_offset, null);
  assert.equal(await featuredResponse(new Request("http://localhost:3000"), ["jobs", "private"]), null);
  assert.equal(await featuredResponse(new Request("http://localhost:3000", { method: "POST" }), ["explore"]), null);
  assert.equal((await featuredResponse(new Request("http://localhost:3000"), ["explore", "night-turn", "assets", "..", "private"]))?.status, 404);
  const movie = await featuredResponse(new Request("http://localhost:3000"), ["explore", "night-turn", "assets", "video.mp4"]);
  assert.equal(movie?.headers.get("location"), `${world.asset_base}video.mp4`);
});

test("replay document keeps controls same-origin and loads assets from the cloud", async t => {
  const old = process.env.RIG_EXPLORE_CATALOG_URL;
  process.env.RIG_EXPLORE_CATALOG_URL = `${origin}/launch-v1/catalog.json`;
  t.after(() => { if (old === undefined) delete process.env.RIG_EXPLORE_CATALOG_URL; else process.env.RIG_EXPLORE_CATALOG_URL = old; });
  t.mock.method(globalThis, "fetch", async (url: string | URL) => String(url).endsWith("catalog.json")
    ? Response.json({ worlds: [world] }) : new Response("<html><head></head><body></body></html>"));
  const response = await featuredResponse(new Request("http://localhost:3000"), ["explore", "night-turn", "assets", "replay", "index.html"]);
  assert.equal(response?.headers.get("content-type"), "text/html; charset=utf-8");
  assert.match(await response!.text(), /<base href="https:\/\/example.public.blob.vercel-storage.com\/launch-v1\/night-turn\/replay\/">/);
});
