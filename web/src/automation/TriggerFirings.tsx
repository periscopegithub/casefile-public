import { useEffect, useState } from "react";
import { Link } from "react-router";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { isAbort } from "../entities/entityRequests";
import { reviewHref } from "../review/reviewUrl";
import { href } from "../router/routes";
import { Button } from "../ui/button";
import { OUTCOME_LABELS } from "./triggerContracts";
import type { TriggerFiring } from "./triggerContracts";
import { loadFirings } from "./triggerRequests";

const FIRST = 50, MAX = 100;
const LINK_CLASS = "text-primary underline-offset-4 hover:underline";
const CELL = "py-1 pr-4 align-top";

export function FiringsTable({ label, items }: { readonly label: string; readonly items: readonly TriggerFiring[] }) {
  return (
    <table aria-label={`Firings of ${label}`} className="w-full text-left text-sm">
      <thead className="text-muted-foreground">
        <tr>
          <th scope="col" className={`${CELL} font-medium`}>Time</th>
          <th scope="col" className={`${CELL} font-medium`}>Record</th>
          <th scope="col" className={`${CELL} font-medium`}>Outcome</th>
          <th scope="col" className={`${CELL} font-medium`}>Detail</th>
          <th scope="col" className={`${CELL} font-medium`}>Proposal</th>
        </tr>
      </thead>
      <tbody>
        {items.map(item => (
          <tr key={item.id} className="border-t border-border">
            <td className={CELL}><time dateTime={item.at}>{new Date(item.at).toLocaleString()}</time></td>
            <td className={CELL}>
              {item.object_id
                ? <span className="flex flex-col gap-0.5">
                  <span className="font-mono text-xs">{item.object_id}</span>
                  <Link className={LINK_CLASS} to={href("graph", { seed: [item.object_id] })}>Show on the graph</Link>
                </span>
                : <span className="font-mono text-xs">{item.link_id ?? "—"}</span>}
            </td>
            <td className={CELL}>{OUTCOME_LABELS[item.outcome]}</td>
            <td className={CELL}>{item.detail}</td>
            <td className={CELL}>
              {item.proposal_id && <span className="flex flex-col gap-0.5">
                <span className="font-mono text-xs">{item.proposal_id}</span>
                <Link className={LINK_CLASS} to={reviewHref("all", item.proposal_id)}>Open proposal</Link>
              </span>}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function TriggerFirings({ triggerId, label, revision }: {
  readonly triggerId: string; readonly label: string; readonly revision: number;
}) {
  const api = useApi();
  const [limit, setLimit] = useState(FIRST);
  const [items, setItems] = useState<readonly TriggerFiring[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    loadFirings(api, triggerId, limit, controller.signal)
      .then(found => { if (!controller.signal.aborted) { setItems(found); setError(""); } })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted || isAbort(cause)) return;
        const message = await errorMessage(cause);
        if (!controller.signal.aborted) setError(message);
      });
    return () => controller.abort();
  }, [api, triggerId, limit, revision]);
  return (
    <div className="flex flex-col gap-2 border-t border-border pt-3">
      <h3 className="text-sm font-semibold">{`Firings · ${label}`}</h3>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      {items === null ? !error && <p role="status" className="text-sm text-muted-foreground">Loading firings…</p>
        : !items.length ? <p className="text-sm text-muted-foreground">No firings yet.</p>
          : <FiringsTable label={label} items={items} />}
      {items !== null && items.length >= limit && limit < MAX && <div>
        <Button type="button" variant="outline" size="sm" onClick={() => setLimit(MAX)}>Show more</Button>
      </div>}
    </div>
  );
}
