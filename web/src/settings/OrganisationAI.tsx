import { useContext, useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { errorMessage } from "../api/client";
import { Deployment } from "../api/deployment";
import { testInProgress } from "../connectionTest";
import { loadAdminActivity, PersonalAISession } from "../personalAI";
import type { AdminActivity, UsageReport } from "../personalAI";
import { effortLabels, effortSchema } from "../personalReasoning";
import { Button } from "../ui/button";
import { allowanceText } from "./aiStatusText";
import { MacConnectionInstructions, useAITransportAllowed } from "./aiTransport";
import { AssistantPluginsSection } from "./AssistantPlugins";
import { changeLabels, count, eventText, statusLine } from "./organisationAIText";
import type { Change } from "./organisationAIText";

const SECTION = "flex flex-col gap-3 rounded-lg border border-border bg-card p-5";
const NATIVE_SELECT = "h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm text-foreground disabled:opacity-50";
const NOTICE = "rounded-lg border border-border bg-muted/40 px-3 py-2 text-sm";

function questionsText(questions: Readonly<Record<string, number>>): string {
  const entries = Object.entries(questions).filter(([, value]) => value > 0);
  return entries.length ? entries.map(([outcome, value]) => `${value} ${outcome}`).join(", ") : "none";
}

export function UsageTable({ caption, rows }: { readonly caption: string; readonly rows: UsageReport["today"] }) {
  return (
    <div role="region" tabIndex={0} aria-label={caption} className="overflow-x-auto">
      <table className="w-full text-sm [&_caption]:pb-1.5 [&_caption]:text-left [&_caption]:font-semibold [&_td]:border-t [&_td]:border-border [&_td]:px-2 [&_td]:py-1.5 [&_th]:px-2 [&_th]:py-1.5 [&_th]:text-left">
        <caption>{caption}</caption>
        <thead className="text-xs text-muted-foreground">
          <tr>
            <th scope="col">Identity</th><th scope="col">Questions</th><th scope="col">Model requests</th>
            <th scope="col">Tests</th><th scope="col">Tokens</th>
          </tr>
        </thead>
        <tbody>
          {rows.length ? rows.map(row => (
            <tr key={row.user_id}>
              <th scope="row" className="border-t border-border font-medium">{row.user_id}</th>
              <td>{questionsText(row.questions)}</td><td>{row.model_requests}</td><td>{row.tests}</td><td>{row.tokens}</td>
            </tr>
          )) : <tr><td colSpan={5}>No Organisation AI use in this period.</td></tr>}
        </tbody>
      </table>
    </div>
  );
}

type SettingsIdentity = { readonly token: string; readonly accountId?: string | undefined };

export function OrganisationAI({ token, accountId }: SettingsIdentity) {
  return <OrganisationAISettings key={JSON.stringify([token, accountId])} token={token} accountId={accountId} />;
}

function OrganisationAISettings({ token, accountId }: SettingsIdentity) {
  const session = useMemo(() => new PersonalAISession(token, { manage: true, accountId }), [token, accountId]);
  const state = useSyncExternalStore(session.subscribe, session.snapshot, session.snapshot);
  const local = useAITransportAllowed();
  const config = useContext(Deployment);
  const [pending, setPending] = useState<Change | null>(null);
  const [activity, setActivity] = useState<AdminActivity | null>(null);
  const [activityError, setActivityError] = useState("");
  useEffect(() => { if (local) void session.start(); return () => session.stop(); }, [session, local]);
  useEffect(() => {
    if (!local || state.busy || !state.status?.can_manage) return;
    const controller = new AbortController();
    const load = () => loadAdminActivity(token, controller.signal)
      .then(value => { if (!controller.signal.aborted) { setActivity(value); setActivityError(""); } },
        async (cause: unknown) => {
          const message = await errorMessage(cause);
          if (!controller.signal.aborted) { setActivity(null); setActivityError(message); }
        });
    void load();
    const timer = setInterval(() => { void load(); }, 10000);
    return () => { controller.abort(); clearInterval(timer); };
  }, [token, local, state.status?.generation, state.status?.can_manage, state.busy]);
  const status = state.status;
  const macConsole = status?.connection_mode === "mac_console" || config?.deployment_profile === "preproduction";
  const testing = testInProgress(state.test ?? null);
  const active = (status?.queued ?? 0) + (status?.running ?? 0);
  const run = (change: Change) => {
    setPending(null);
    switch (change.kind) {
      case "model": return void session.action("model", change.model);
      case "effort": return void session.setEffort(change.effort);
      default: return void session.action(change.kind);
    }
  };
  const request = (change: Change) => { if (active > 0) setPending(change); else run(change); };
  return (
    <div className="flex max-w-[960px] flex-col gap-6">
      <section className={SECTION}>
        <h2 className="text-xl font-semibold">Organisation AI</h2>
        <p className="text-sm">One AI connection serves every user in this deployment. Changes here apply to everyone.</p>
        {!local && (
          <p className={NOTICE}>Open Ontograph at the API’s http://127.0.0.1 address on this Mac to manage Organisation AI.</p>
        )}
        {local && !status && !state.error && <p role="status" className="text-sm">Checking the connection…</p>}
        {status && !status.enabled && <p className={NOTICE}>{status.disabled_by_profile
          ? "Organisation AI is turned off by this deployment’s assistant profile."
          : "Organisation AI is not running. Start both the API and worker with --personal-ai."}</p>}
        {status?.enabled && status.can_manage !== false && <>
          <p role="status" className="text-sm"><strong>{statusLine(status)}</strong></p>
          {active > 0 && (
            <p className="text-sm text-muted-foreground">
              {count(status.queued ?? 0, "question")} queued · {status.running ?? 0} running.
            </p>
          )}
          <label className="flex max-w-[420px] flex-col gap-1.5 text-sm font-medium">Model
            <select className={NATIVE_SELECT} value={status.model ?? ""} disabled={state.busy || !state.models.length}
              onChange={event => { if (event.target.value) request({ kind: "model", model: event.target.value }); }}>
              <option value="" disabled>Select a model</option>
              {status.model && !state.models.some(model => model.slug === status.model)
                && <option value={status.model}>{status.model}</option>}
              {state.models.map(model => <option key={model.slug} value={model.slug}>{model.display_name}</option>)}
            </select>
          </label>
          <label className="flex max-w-[420px] flex-col gap-1.5 text-sm font-medium">Thinking effort
            <select className={NATIVE_SELECT} value={status.effort}
              disabled={state.busy || !status.connected || !status.model || !state.models.length}
              onChange={event => request({ kind: "effort", effort: effortSchema.parse(event.target.value) })}>
              {!status.supported_efforts.includes(status.effort)
                && <option value={status.effort} disabled>{effortLabels[status.effort]} (unavailable)</option>}
              {status.supported_efforts.map(effort => <option key={effort} value={effort}>{effortLabels[effort]}</option>)}
            </select>
          </label>
          <p className="text-sm text-muted-foreground">
            Up to {status.time_budget_seconds / 60} minutes per question, including tool calls. A Test uses 1 request of
            today’s allowance.
          </p>
          {status.connected && status.model && !status.ready && (
            <p className={NOTICE}>Test this model and effort before anyone can ask a question.</p>
          )}
          {macConsole && <MacConnectionInstructions url={status.connection_console_url ?? config?.connection_console_url} />}
          {pending ? (
            <div role="alertdialog" aria-label="Confirm change"
              className="flex flex-col gap-3 rounded-lg border border-primary px-4 py-3 text-sm">
              <p>
                {changeLabels[pending.kind]} stops {count(active, "question")} in progress. Their askers see the reason and
                can ask again. Continue?
              </p>
              <div className="flex gap-2">
                <Button type="button" onClick={() => run(pending)}>Continue</Button>
                <Button type="button" variant="outline" onClick={() => setPending(null)}>Keep them running</Button>
              </div>
            </div>
          ) : (
            <div className="flex flex-wrap gap-2">
              {!macConsole && (
                <Button type="button" variant="outline" disabled={state.busy} onClick={() => request({ kind: "connect" })}>
                  {status.connected ? "Reconnect" : "Connect ChatGPT"}
                </Button>
              )}
              <Button type="button" variant="outline" disabled={state.busy || testing || !status.connected || !status.model}
                onClick={() => request({ kind: "test" })}>{state.testUncertain ? "Recover test" : "Test"}</Button>
              <Button type="button" variant="outline" disabled={state.busy || !status.connected}
                onClick={() => request({ kind: "disconnect" })}>Disconnect</Button>
            </div>
          )}
        </>}
        {status?.can_manage === false && (
          <p className={NOTICE}>Only an authorised AI administrator can manage this connection.</p>
        )}
        {!macConsole && state.authorizeURL && (
          <p className="text-sm">
            <a className="text-primary underline underline-offset-4" href={state.authorizeURL} target="_blank"
              rel="noopener noreferrer">Continue to OpenAI authorization (opens a new window)</a>
          </p>
        )}
        {testing && <>
          <p role="status" className="text-sm">
            Connection test {state.test?.status}. You can leave this page; the worker continues the test.
          </p>
          <div>
            <Button type="button" variant="outline" disabled={state.busy}
              onClick={() => { void session.cancelTest(); }}>Cancel test</Button>
          </div>
        </>}
        {state.testError && <p role="alert" className="text-sm text-destructive">{state.testError}</p>}
        {local && (
          <div>
            <Button type="button" variant="outline" disabled={state.busy}
              onClick={() => { void session.refresh(); }}>Refresh status</Button>
          </div>
        )}
        {state.busy && <p role="status" className="text-sm">Updating the connection…</p>}
        {state.notice && <p role="status" className="text-sm">{state.notice}</p>}
        {(state.error || status?.error) && <p role="alert" className="text-sm text-destructive">{state.error || status?.error}</p>}
      </section>
      {status?.enabled && (
        <section className={SECTION}>
          <h3 className="text-base font-semibold">Allowance today</h3>
          <p className="text-sm">{allowanceText(status)}.</p>
          <p className="text-sm text-muted-foreground">Shared by every identity, including Tests.</p>
        </section>
      )}
      <section className={SECTION}>
        <h3 className="text-base font-semibold">Usage by person</h3>
        <p className="text-sm text-muted-foreground">Counts only. Questions, answers and traces stay private to each asker.</p>
        {activity ? <>
          <UsageTable caption="Today" rows={activity.usage.today} />
          <UsageTable caption="Last 7 days" rows={activity.usage.last_7_days} />
        </> : !activityError && <p role="status" className="text-sm">Loading usage…</p>}
      </section>
      <section className={SECTION}>
        <h3 className="text-base font-semibold">Activity</h3>
        {activity && (activity.events.length ? (
          <ol className="flex flex-col gap-2 text-sm">
            {activity.events.map(event => (
              <li key={event.id} data-outcome={event.outcome}
                className="grid grid-cols-[minmax(150px,max-content)_1fr] gap-3 border-b border-border pb-2">
                <time dateTime={event.created_at} className="text-muted-foreground tabular-nums">
                  {new Date(event.created_at).toLocaleString()}
                </time>
                <span><strong>{event.actor}</strong> {eventText(event)}</span>
              </li>
            ))}
          </ol>
        ) : <p className="text-sm text-muted-foreground">No administrator activity yet.</p>)}
        {activityError && <p role="alert" className="text-sm text-destructive">{activityError}</p>}
      </section>
      {local && status?.can_manage && (
        <section className={SECTION}>
          <h3 className="text-base font-semibold">Assistant plugins</h3>
          <AssistantPluginsSection owner />
        </section>
      )}
    </div>
  );
}
