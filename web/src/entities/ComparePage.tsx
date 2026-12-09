import { useEffect, useMemo, useState } from "react";
import type { JSX } from "react";
import { HTTPError } from "ky";
import { Link, useSearchParams } from "react-router";
import { Network } from "lucide-react";
import { useApi } from "../api/session";
import { usePresentation } from "../api/usePresentation";
import { useViewContext } from "../copilot/viewContext";
import type { ViewSnapshot } from "../copilot/viewContextContract";
import { href } from "../router/routes";
import { buttonVariants } from "../ui/button";
import { COMPARE_LIMIT, parseCompareIds, validCompare } from "./compareIds";
import { ComparePairSection } from "./ComparePairSection";
import { CompareTable } from "./CompareTable";
import { compareManySchema } from "./entityContracts";
import type { CompareMany } from "./entityContracts";
import { COMPARE_FAILED, COMPARE_NOT_FOUND, failureMessage, isAbort } from "./entityRequests";

type Outcome =
  | { readonly key: string; readonly result: CompareMany; readonly error: null }
  | { readonly key: string; readonly result: null; readonly error: string };

export function ComparePage(): JSX.Element {
  const [searchParams] = useSearchParams();
  const key = parseCompareIds(searchParams.get("ids")).join(",");
  const ids = useMemo(() => parseCompareIds(key), [key]);
  const valid = validCompare(ids);
  const client = useApi();
  const { presentation } = usePresentation();
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  useViewContext(useMemo<ViewSnapshot>(() => ({ view: "entities.compare", title: "Compare", object_ids: ids }), [ids]));

  useEffect(() => {
    if (!valid) return;
    const controller = new AbortController();
    client.post("objects/compare-many", { json: { object_ids: ids }, signal: controller.signal }).json()
      .then(raw => {
        if (!controller.signal.aborted) setOutcome({ key, result: compareManySchema.parse(raw), error: null });
      })
      .catch(async (error: unknown) => {
        if (controller.signal.aborted || isAbort(error)) return;
        const message = error instanceof HTTPError && error.response.status === 404
          ? COMPARE_NOT_FOUND : await failureMessage(error, COMPARE_FAILED);
        if (!controller.signal.aborted) setOutcome({ key, result: null, error: message });
      });
    return () => controller.abort();
  }, [client, ids, key, valid]);

  const current = outcome?.key === key ? outcome : null;

  return (
    <section className="flex flex-col gap-4">
      <h1 className="font-heading text-2xl font-semibold text-foreground">Compare</h1>
      {!valid && <p role="alert" className="text-sm text-destructive">{COMPARE_LIMIT}</p>}
      {valid && current === null && <p role="status" className="text-sm text-muted-foreground">Loading comparison…</p>}
      {valid && current?.error && <p role="alert" className="text-sm text-destructive">{current.error}</p>}
      {valid && current?.result && (
        <>
          <div className="flex items-center justify-between gap-4">
            <p className="text-sm text-muted-foreground">{`Comparing ${ids.length} entities`}</p>
            <Link to={href("graph", { seed: ids })} className={buttonVariants({ variant: "outline", size: "sm" })}>
              <Network aria-hidden="true" />
              Open in Graph
            </Link>
          </div>
          <CompareTable result={current.result} presentation={presentation} />
          {ids.length === 2 && current.result.pair && (
            <ComparePairSection pair={current.result.pair} presentation={presentation} />
          )}
        </>
      )}
    </section>
  );
}
