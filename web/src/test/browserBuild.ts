import {chromium, type Browser, type Page, type Request} from "@playwright/test";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import {build} from "vite";

const webRoot = decodeURIComponent(new URL("../../", import.meta.url).pathname);
export const sourcePath = (file: string) => decodeURIComponent(new URL(`../${file}`, import.meta.url).pathname);
export const origin = "http://127.0.0.1:8081";

export type Bundle = {readonly script: string; readonly css: string};

const entryId = "browser-build-entry.tsx";

export async function bundle(entry: string): Promise<Bundle> {
  const result = await build({configFile: false, envDir: false, logLevel: "error", root: webRoot,
    plugins: [react(), tailwindcss(), {name: "browser-build-entry", resolveId: id => id === entryId ? id : null,
      load: id => id === entryId ? entry : null}],
    build: {write: false, minify: false, assetsInlineLimit: () => true,
      rollupOptions: {input: entryId, output: {inlineDynamicImports: true}}}});
  if (!("output" in result)) throw new Error("Missing bundle");
  const script = result.output.flatMap(item => item.type === "chunk" ? [item.code] : []).join("\n");
  const css = result.output.flatMap(item =>
    item.type === "asset" && item.fileName.endsWith(".css") ? [String(item.source)] : []).join("\n");
  return {script, css};
}

export type Sent = {readonly method: string; readonly path: string; readonly body: unknown};
export type Reply = {readonly status?: number; readonly json: unknown}
  | {readonly status?: number; readonly body: string; readonly contentType: string} | "abort" | undefined;
export type Opened = {readonly browser: Browser; readonly page: Page; readonly sent: Sent[]; readonly requests: string[];
  readonly errors: string[]};
export type PageOptions = {readonly path?: string; readonly width?: number; readonly height?: number;
  readonly colorScheme?: "light" | "dark"};

const html = '<!doctype html><html lang="en" class="dark"><head><meta charset="utf-8"><link rel="stylesheet" href="/test.css">'
  + '</head><body><div id="root"></div><script type="module" src="/test.js"></script></body></html>';

export async function openPage(code: Bundle, reply: (path: string, request: Request) => Reply | Promise<Reply> = () => undefined,
  options: PageOptions = {}): Promise<Opened> {
  const browser = await chromium.launch({headless: true});
  const page = await browser.newPage({viewport: {width: options.width ?? 1280, height: options.height ?? 800},
    colorScheme: options.colorScheme ?? "light"});
  const sent: Sent[] = [], requests: string[] = [], errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", async route => {
    const request = route.request(), url = new URL(request.url()), method = request.method();
    requests.push(request.url());
    if (url.origin !== origin) { errors.push(`Request to another origin ${method} ${url.href}`); return route.abort(); }
    if (request.isNavigationRequest() && !url.pathname.startsWith("/api/")) {
      return route.fulfill({contentType: "text/html; charset=utf-8", body: html});
    }
    if (url.pathname === "/test.js") return route.fulfill({contentType: "text/javascript", body: code.script});
    if (url.pathname === "/test.css") return route.fulfill({contentType: "text/css", body: code.css});
    if (method !== "GET") sent.push({method, path: url.pathname, body: request.postData() ? request.postDataJSON() : null});
    const answer = await reply(url.pathname, request);
    if (answer === "abort") return route.abort();
    if (answer) return route.fulfill("json" in answer ? {status: answer.status ?? 200, json: answer.json}
      : {status: answer.status ?? 200, contentType: answer.contentType, body: answer.body});
    errors.push(`Unexpected request ${method} ${url.pathname}`); return route.abort();
  });
  await page.goto(`${origin}${options.path ?? "/"}`);
  return {browser, page, sent, requests, errors};
}
