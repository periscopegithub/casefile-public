import { chromium } from "@playwright/test";
import { expect } from "vitest";
import { bundle, sourcePath } from "../test/browserBuild";
import type { Run } from "./runContracts";
import { controlRun } from "./turnControlsFixtures";

type Options = {
  readonly run?: Run; readonly editable?: boolean; readonly historyOnly?: boolean; readonly busy?: boolean;
  readonly aiReady?: boolean; readonly resend?: boolean; readonly cancelError?: string; readonly resendError?: string;
  readonly hold?: boolean;
};
let script = "", styles = "";
export async function buildControlsHarness(): Promise<void> {
  const code = await bundle(`
      import React,{useRef,useState}from'react';import{createRoot}from'react-dom/client';
      import{TurnControls,TurnElapsed}from'${sourcePath("assistant/TurnControls.tsx")}';
      import{AssistantLayers}from'${sourcePath("assistant/AssistantLayers.tsx")}';
      import'${sourcePath("styles/app.css")}';
      function App(){const initial=JSON.parse(document.getElementById('initial').textContent);
        const[run,setRun]=useState(initial.run),[editable,setEditable]=useState(initial.editable),[busy,setBusy]=useState(initial.busy);
        const[historyOnly,setHistory]=useState(initial.historyOnly),[aiReady,setReady]=useState(initial.aiReady);
        const[open,setOpen]=useState(true),[cancels,setCancels]=useState(0),[resends,setResends]=useState([]),[closed,setClosed]=useState(0);
        const resolve=useRef(null);
        async function cancel(){setCancels(value=>value+1);if(initial.hold)await new Promise(done=>resolve.current=done);
          if(initial.cancelError)throw new Error(initial.cancelError);}
        async function resend(){setResends(value=>[...value,run]);if(initial.hold)await new Promise(done=>resolve.current=done);
          if(initial.resendError)throw new Error(initial.resendError);}
        return <main className="p-6 text-foreground"><h1>Turn controls fixture</h1><div>
          <button onClick={()=>setRun({...run,id:'replacement-run'})}>Switch run</button>
          <button onClick={()=>setRun({...run,status:'completed'})}>Complete run</button>
          <button onClick={()=>setEditable(!editable)}>Toggle edit</button><button onClick={()=>setBusy(!busy)}>Toggle busy</button>
          <button onClick={()=>setHistory(!historyOnly)}>Toggle history</button><button onClick={()=>setReady(!aiReady)}>Toggle readiness</button>
          <button onClick={()=>setOpen(!open)}>Toggle controls</button><button onClick={()=>resolve.current?.()}>Release callback</button>
          </div><AssistantLayers onClose={()=>setClosed(value=>value+1)}>
          <section id="controls" className="mt-4 box-border w-[400px] max-w-full rounded-lg border border-border bg-card p-4">
            {open&&<><TurnElapsed run={run} historyOnly={historyOnly}/><TurnControls run={run} editable={editable} historyOnly={historyOnly}
              busy={busy} aiReady={aiReady} onCancel={cancel} {...(initial.resend?{rerun:{blocked:false,onEdit:()=>{},onRerun:resend}}:{})}/></>}
          </section></AssistantLayers><output id="cancels">{cancels}</output><output id="resends">{JSON.stringify(resends)}</output>
          <output id="closed">{closed}</output></main>;
      }createRoot(document.getElementById('root')).render(<App/>);`);
  script = code.script; styles = code.css;
}
export async function openControls(options: Options = {}) {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 }, serviceWorkers: "block" });
  await page.clock.install({ time: new Date("2026-10-11T00:00:00Z") });
  await page.clock.pauseAt(new Date("2026-10-11T00:01:05Z"));
  const errors: string[] = [], requests: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", async route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin !== "http://127.0.0.1:8077" || request.method() !== "GET") {
      errors.push(`Forbidden request: ${request.method()} ${url.origin}${url.pathname}`); return route.abort();
    }
    requests.push(url.pathname);
    if (url.pathname === "/") return route.fulfill({ contentType: "text/html", body:
      `<html lang="en"><head><title>Turn controls fixture</title><link rel="stylesheet" href="/test-styles"></head><body><div id="root"></div><script id="initial" type="application/json">${JSON.stringify({run:controlRun,editable:true,historyOnly:false,busy:false,aiReady:true,resend:true,...options}).replaceAll("<", "\\u003c")}</script><script type="module" src="/test.js"></script></body></html>` });
    if (url.pathname === "/test.js") return route.fulfill({ contentType: "text/javascript", body: script });
    if (url.pathname === "/test-styles") return route.fulfill({ contentType: "text/css", body: styles });
    errors.push(`Unexpected request: ${url.pathname}`); return route.abort();
  });
  await page.goto("http://127.0.0.1:8077");
  return { page, requests, close: async () => { await browser.close(); expect(errors).toEqual([]); } };
}
