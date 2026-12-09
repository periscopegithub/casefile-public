import { useState } from "react";
import { Link } from "react-router";
import { z } from "zod";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { useCurrentVersion } from "../data/useCurrentVersion";
import { reviewHref } from "../review/reviewUrl";
import type { TypeChangeRequest, TypePreview } from "../typeContracts";
import { Button } from "../ui/button";
import { Textarea } from "../ui/textarea";
import { ImpactSummary } from "./TypeImpact";
import type { ImpactSubject } from "./TypeImpact";
import { previewTypeChange, proposeTypeChange } from "./schemaRequests";

export type Located = { readonly path: string; readonly message: string };

const locatedSchema = z.object({ detail: z.object({ path: z.string(), message: z.string() }) });

async function locatedOf(cause: unknown): Promise<Located | null> {
  const response = typeof cause === "object" && cause !== null && "response" in cause ? cause.response : null;
  if (!(response instanceof Response) || response.status !== 422) return null;
  const raw: unknown = await response.clone().json().catch(() => null);
  const located = locatedSchema.safeParse(raw);
  return located.success ? located.data.detail : null;
}

export function ProposeFooter({ title, subject, request, blocked, onLocated, onCancel, onSent }: {
  readonly title: string; readonly subject: ImpactSubject; readonly request: (reason: string) => TypeChangeRequest;
  readonly blocked: string; readonly onLocated: (located: Located | null) => boolean; readonly onCancel: () => void;
  readonly onSent: () => void;
}) {
  const api = useApi();
  const current = useCurrentVersion();
  const [reason, setReason] = useState("");
  const [preview, setPreview] = useState<{ readonly key: string; readonly result: TypePreview } | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const key = JSON.stringify(request(""));
  const reasonOk = reason.trim().length >= 3 && reason.length <= 2000;
  const version = current.version;
  async function run(task: () => Promise<void>) {
    setBusy(true); setMessage(""); onLocated(null);
    try { await task(); } catch (cause: unknown) {
      const located = await locatedOf(cause);
      if (located && onLocated(located)) return;
      setMessage(located ? located.message : await errorMessage(cause));
    } finally { setBusy(false); }
  }
  const showPreview = () => run(async () => {
    setPreview({ key, result: await previewTypeChange(api, request(reason)) });
  });
  const submit = () => run(async () => {
    if (version === null) return;
    await proposeTypeChange(api, title, version, request(reason));
    setSent(true);
    onSent();
  });
  if (sent) {
    return (
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <p role="status">Proposal sent for review.</p>
        <Link className="text-primary underline-offset-4 hover:underline" to={reviewHref("mine")}>Open Review</Link>
        <Button type="button" variant="outline" onClick={onCancel}>Close</Button>
      </div>
    );
  }
  const disabled = busy || !!blocked || !reasonOk;
  return (
    <div className="flex flex-col gap-3 border-t border-border pt-3">
      <label className="flex flex-col gap-1 text-sm font-medium">Why
        <Textarea id="type-reason" value={reason} required minLength={3} maxLength={2000} disabled={busy}
          placeholder="Explain the change to the eligible approver" onChange={event => setReason(event.target.value)} />
      </label>
      {blocked && <p className="text-sm text-muted-foreground">{blocked}</p>}
      {current.error && <p role="alert" className="text-sm text-destructive">{current.error}</p>}
      {message && <p role="alert" className="text-sm text-destructive">{message}</p>}
      {preview?.key === key && <ImpactSummary preview={preview.result} subject={subject} />}
      <div className="flex gap-2">
        <Button type="button" variant="outline" disabled={busy} onClick={onCancel}>Cancel</Button>
        <Button type="button" variant="outline" disabled={disabled} onClick={() => void showPreview()}>Preview impact</Button>
        <Button type="button" disabled={disabled || version === null} onClick={() => void submit()}>Submit for review</Button>
      </div>
    </div>
  );
}
