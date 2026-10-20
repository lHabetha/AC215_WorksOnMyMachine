// Forwards /api/* to the origin with the Cloudflare Access service token (docs/ms2/frontend-contract.md 7); static
// files never reach this script (wrangler.jsonc). Method, body, cookies and Set-Cookie pass through unchanged, and a
// redirect from the origin goes back to the browser as it is, which the app reads as an ended session.
interface Env {
  ORIGIN: string;
  CF_ACCESS_CLIENT_ID: string; // Worker secrets, never in the repo
  CF_ACCESS_CLIENT_SECRET: string;
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    const upstream = new Request(new URL(url.pathname + url.search, env.ORIGIN), request);
    upstream.headers.set("CF-Access-Client-Id", env.CF_ACCESS_CLIENT_ID);
    upstream.headers.set("CF-Access-Client-Secret", env.CF_ACCESS_CLIENT_SECRET);
    return fetch(upstream, { redirect: "manual" });
  },
};
