import { PreproductionError, PublicConfig } from "./preproduction-contract.mjs";

export const privateHeaders = Object.freeze({
  "Cache-Control": "private, no-store, max-age=0",
  "CDN-Cache-Control": "no-store", "Vercel-CDN-Cache-Control": "no-store",
  "Pragma": "no-cache", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
  "X-Robots-Tag": "noindex, nofollow, noarchive",
  "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
});

export function routing(configInput, secret) {
  const config = PublicConfig.parse(configInput);
  if (!/^[A-Za-z0-9_-]{32,512}$/.test(secret)) throw new PreproductionError("origin-secret-format");
  const publicHost = new URL(config.publicOrigin).hostname;
  return {version: 3, routes: [
    {src: "^/.*$", missing: [{type: "host", value: {eq: publicHost}}], status: 404, headers: privateHeaders},
    {src: "^.*(?:%|\\\\|//).*$", status: 400, headers: privateHeaders},
    {src: "^/(?:.*/)?\\.{1,2}(?:/.*)?$", status: 400, headers: privateHeaders},
    {src: "^/api/personal-ai/(?:connect|callback|test|sync)(?:/.*)?$", caseSensitive: false,
      status: 404, headers: privateHeaders},
    {src: "^(/api(?:/.*)?)$", caseSensitive: false, dest: `${config.upstreamOrigin}$1`,
      headers: privateHeaders, transforms: [
        {type: "request.headers", op: "set", target: {key: "x-origin-secret"}, args: secret},
        ...Object.entries(privateHeaders).map(([key, args]) => ({type: "response.headers", op: "set", target: {key}, args})),
      ]},
    {src: "^/.*$", headers: {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow, noarchive",
      "Content-Security-Policy": `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self' ${config.supabaseUrl}; frame-ancestors 'none'; base-uri 'self'; object-src 'none'`}, continue: true},
    {handle: "filesystem"},
    {src: "^/api(?:/.*)?$", caseSensitive: false, status: 404, headers: privateHeaders},
    {src: "^/(?!assets(?:/|$)).*$", methods: ["GET", "HEAD"], dest: "/index.html", headers: {"Cache-Control": "no-store"}},
    {src: "^/.*$", status: 404, headers: privateHeaders},
  ]};
}
