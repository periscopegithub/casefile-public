import { useMemo, useState } from "react";
import { parseAsStringLiteral, useQueryState } from "nuqs";
import { usePresentation } from "../../api/usePresentation";
import { useViewContext } from "../../copilot/viewContext";
import { AddRelationshipWizard } from "../../proposals/AddRelationshipWizard";
import { ProposalDialog } from "../../proposals/ProposalDialog";
import { changeDraft, entityDraft, pinDraft, pinFromRow, retireDraft } from "../../proposals/proposalDraft";
import type { ProposalDraft } from "../../proposals/proposalDraft";
import { NotFound } from "../../router/NotFound";
import { routeTabs } from "../../router/routes";
import { Button } from "../../ui/button";
import { Skeleton } from "../../ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../../ui/tabs";
import type { EntityDetail as Detail, TimelineItem } from "./detailContracts";
import { detailView } from "./detailView";
import type { DetailStatus } from "./detailView";
import { EntityFieldsCard } from "./EntityFieldsCard";
import { EntityHeader } from "./EntityHeader";
import type { FieldGroup, FieldRow } from "./fieldRows";
import { RelationshipPanel } from "./RelationshipPanel";
import { TimelineTab } from "./TimelineTab";
import { useEntityDetail, useEntityTimeline } from "./useEntityDetail";

const tabParser = parseAsStringLiteral(routeTabs.entity).withDefault("overview")
  .withOptions({ shallow: false, history: "push" });
const NO_ITEMS: readonly TimelineItem[] = [];

function LoadingEntity() {
  return (
    <div className="flex flex-col gap-6" aria-busy="true" aria-label="Loading entity">
      <Skeleton className="h-4 w-64" />
      <div className="flex items-center gap-3">
        <Skeleton className="h-8 w-8 rounded-full" />
        <Skeleton className="h-7 w-48" />
      </div>
      <div className="grid grid-cols-3 gap-6">
        <Skeleton className="col-span-2 h-64 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    </div>
  );
}

function retireFor(detail: Detail, item: TimelineItem): ProposalDraft {
  const own = detail.object.name, other = item.other.name;
  const [sourceName, targetName] = item.direction === "incoming" ? [other, own] : [own, other];
  return retireDraft({ id: item.link_id, label: item.label, sourceName, targetName });
}

export function EntityDetail({ typeId, objectId }: { readonly typeId: string; readonly objectId: string }) {
  const entity = useEntityDetail(objectId);
  const timeline = useEntityTimeline(objectId);
  const { presentation } = usePresentation();
  const [tab, setTab] = useQueryState("tab", tabParser);
  const [draft, setDraft] = useState<ProposalDraft | null>(null);
  const [wizard, setWizard] = useState(false);

  const detail = entity.value;
  const items = timeline.value?.items ?? NO_ITEMS;
  const status: DetailStatus = entity.status === "missing" || timeline.status === "missing"
    || (detail !== null && detail.object.type_id !== typeId) ? "missing" : entity.status;

  useViewContext(useMemo(() => detailView({ status, detail, items }, typeId), [status, detail, items, typeId]));

  if (status === "missing") return <NotFound />;
  if (status === "error") {
    return (
      <section className="flex flex-col items-start gap-3">
        <p role="alert" className="text-sm text-destructive">{entity.error}</p>
        <Button variant="outline" onClick={() => { entity.reload(); timeline.reload(); }}>Retry</Button>
      </section>
    );
  }
  if (detail === null) return <LoadingEntity />;

  const { object } = detail;
  const onUse = (group: FieldGroup, row: FieldRow) => setDraft(pinDraft(pinFromRow(detail, group, row)));

  return (
    <section className="flex flex-col gap-6">
      <EntityHeader detail={detail} presentation={presentation}
        onProposeChange={() => setDraft(changeDraft({ id: object.id, name: object.name, type_id: object.type_id }))}
        onProposeEntity={() => setDraft(entityDraft(object.type_id))} />
      <Tabs value={tab} onValueChange={value => { if (value === "overview" || value === "timeline") void setTab(value); }}>
        <TabsList>
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="timeline">Timeline</TabsTrigger>
        </TabsList>
        <TabsContent value="overview">
          <div className="mt-4 grid grid-cols-3 gap-6">
            <div className="col-span-2">
              <EntityFieldsCard detail={detail} presentation={presentation} onUse={onUse} />
            </div>
            <div className="col-span-1">
              <RelationshipPanel items={items} truncated={timeline.value?.truncated ?? false} status={timeline.status}
                error={timeline.error} presentation={presentation} onAdd={() => setWizard(true)}
                onRetire={item => setDraft(retireFor(detail, item))} onRetry={timeline.reload} />
            </div>
          </div>
        </TabsContent>
        <TabsContent value="timeline">
          <div className="mt-4">
            <TimelineTab items={items} truncated={timeline.value?.truncated ?? false} status={timeline.status}
              error={timeline.error} presentation={presentation} onRetry={timeline.reload} />
          </div>
        </TabsContent>
      </Tabs>
      {draft !== null && <ProposalDialog draft={draft} onClose={() => setDraft(null)} />}
      {wizard && (
        <AddRelationshipWizard from={{ id: object.id, name: object.name, type_id: object.type_id }}
          onClose={() => setWizard(false)} />
      )}
    </section>
  );
}
