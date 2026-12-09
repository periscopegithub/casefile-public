import { chromium, type Request } from "@playwright/test";
import { expect } from "vitest";
import { localConfig, presentation, sessions } from "../shell/shellTestSupport";
import { bundle, sourcePath } from "../test/browserBuild";

type Reply = { readonly body: unknown; readonly status?: number };
type Options = {
  readonly query?: string;
  readonly selectedIds?: readonly string[];
  readonly disabled?: boolean;
  readonly clock?: boolean;
  readonly respond?: (request: Request) => Reply | Promise<Reply>;
};
let script = "", styles = "";
export async function buildMentionsHarness(): Promise<void> {
  const code = await bundle(`
        import React,{useState}from'react';import{createRoot}from'react-dom/client';
        import{ContextMentions}from'${sourcePath("assistant/ContextMentions.tsx")}';
        import{SessionContext}from'${sourcePath("api/session.ts")}';import{PresentationProvider}from'${sourcePath("api/usePresentation.ts")}';
        import'${sourcePath("styles/app.css")}';
        const signedIn=${JSON.stringify({ config: localConfig, session: sessions.cara })};
        function App(){const initial=JSON.parse(document.getElementById('initial').textContent);
          const[query,setQuery]=useState(initial.query),[selected,setSelected]=useState(initial.selectedIds),[disabled,setDisabled]=useState(initial.disabled);
          const[token,setToken]=useState('synthetic-alice'),[open,setOpen]=useState(true);
          const[objects,setObjects]=useState([]),[active,setActive]=useState(''),[preview,setPreview]=useState('');
          return <SessionContext.Provider value={{...signedIn,token,signOut(){},refresh(){}}}><PresentationProvider>
            <main className="p-6 text-foreground"><h1>Context mention fixture</h1>
            <div className="mb-4 flex gap-2">
              <button onClick={()=>setToken('synthetic-bob')}>Switch identity</button>
              <button onClick={()=>setOpen(!open)}>Toggle picker</button><button onClick={()=>setDisabled(!disabled)}>Toggle disabled</button>
            </div>
            <label>Search context <input aria-label="Search context" value={query} onChange={event=>setQuery(event.target.value)}/></label>
            <label>Active option <input aria-label="Active option" value={active} onChange={event=>setActive(event.target.value)}/></label>
            <div id="picker" className="mt-4 max-h-60 w-[400px] max-w-full overflow-y-auto rounded-lg border border-border bg-card">
              {open&&<ContextMentions id="mentions" activeId={active||undefined} query={query} selectedIds={selected} disabled={disabled}
                onObject={object=>{setObjects(value=>[...value,object]);setSelected(value=>[...value,object.id]);}}
                onPreview={setPreview}/>}</div>
            <output id="objects">{JSON.stringify(objects)}</output><output id="preview">{preview}</output>
          </main></PresentationProvider></SessionContext.Provider>;
        }createRoot(document.getElementById('root')).render(<App/>);`);
  script = code.script; styles = code.css;
}

export function entity(id: string, name: string, type_id: string) {
  return { id, name, type_id };
}

export function fixtureReply(request: Request): Reply {
  const url = new URL(request.url());
  const prefix = request.headers()["authorization"] === "Bearer synthetic-bob" ? "Bob " : "";
  const items = Array.from({ length: 6 }, (_, index) => entity(`object-${index + 1}`, `${prefix}Object ${index + 1}`, "account"));
  const q = url.searchParams.get("q")?.toLowerCase() ?? "";
  return { body: { items: items.filter(item => item.name.toLowerCase().includes(q)) } };
}

export async function openMentions(options: Options = {}) {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, serviceWorkers: "block" });
  if (options.clock) {
    await page.clock.install({ time: new Date("2026-10-11T00:00:00Z") });
    await page.clock.pauseAt(new Date("2026-10-11T00:00:01Z"));
  }
  const requests: Request[] = [], errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.addInitScript(() => {
    const original = window.fetch;
    window.fetch = (input, init) => {
      const signal = input instanceof Request ? input.signal : init?.signal;
      const url = input instanceof Request ? input.url : String(input);
      signal?.addEventListener("abort", () => document.getElementById("aborted")?.append(`${url}\n`), { once: true });
      return original(input, init);
    };
  });
  await page.route("**/*", async route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin !== "http://127.0.0.1:8077" || request.method() !== "GET") {
      errors.push(`Forbidden request: ${request.method()} ${url.origin}${url.pathname}`);
      return route.abort();
    }
    if (url.pathname === "/") return route.fulfill({ contentType: "text/html", body:
      `<html lang="en"><head><title>Context mention fixture</title><link rel="stylesheet" href="/test-styles"></head><body><div id="root"></div><pre id="aborted" hidden></pre><script id="initial" type="application/json">${JSON.stringify({ query: options.query ?? "", selectedIds: options.selectedIds ?? [], disabled: options.disabled ?? false })}</script><script type="module" src="/test.js"></script></body></html>` });
    if (url.pathname === "/test.js") return route.fulfill({ contentType: "text/javascript", body: script });
    if (url.pathname === "/test-styles") return route.fulfill({ contentType: "text/css", body: styles });
    if (url.pathname === "/api/presentation") return route.fulfill({ json: presentation });
    if (url.pathname !== "/api/entities/search") {
      errors.push(`Unexpected route: ${url.pathname}`); return route.abort();
    }
    requests.push(request);
    const response = await (options.respond ?? fixtureReply)(request);
    await route.fulfill({ status: response.status ?? 200, json: response.body }).catch(error => {
      if (!request.failure() && !page.isClosed()) throw error;
    });
  });
  await page.goto("http://127.0.0.1:8077");
  return { page, requests, errors, close: async () => { await browser.close(); expect(errors).toEqual([]); } };
}
