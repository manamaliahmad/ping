// Ping router — ping.arexora.com front door.
// Bulk content (detail pages, icons, agent pages, big data JSON) is served
// from the R2 bucket 'ping-site'; everything else falls through to the
// Cloudflare Pages origin (agenttrust-hub.pages.dev), whose Functions
// (/api/track, /api/stats) keep working behind this Worker.
const R2_PREFIXES = ["/servers/", "/icons/", "/agents/"];
const PAGES_ORIGIN = "https://agenttrust-hub.pages.dev";

function isR2Path(pathname) {
  if (R2_PREFIXES.some((p) => pathname.startsWith(p))) return true;
  // top-level data JSON (servers-data.json, agents-data.json, agentic-*.json, ...)
  return /^\/[^/]+\.json$/.test(pathname);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if ((request.method === "GET" || request.method === "HEAD") && isR2Path(url.pathname)) {
      const key = decodeURIComponent(url.pathname.slice(1));
      const obj = await env.BUCKET.get(key);
      if (!obj) {
        return new Response("Not found", { status: 404, headers: { "Content-Type": "text/plain" } });
      }
      const headers = new Headers();
      obj.writeHttpMetadata(headers);
      headers.set("ETag", obj.httpEtag);
      if (!headers.has("Cache-Control")) headers.set("Cache-Control", "public, max-age=3600");
      if (request.method === "HEAD") return new Response(null, { headers });
      return new Response(obj.body, { headers });
    }

    // Fall through to the Pages origin (shell pages, assets, /api/* Functions).
    const originUrl = new URL(url.pathname + url.search, PAGES_ORIGIN);
    return fetch(originUrl, request);
  },
};
