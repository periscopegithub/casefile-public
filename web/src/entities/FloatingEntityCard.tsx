import { useEffect, useRef, useState } from "react";
import type { JSX } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router";
import { ExternalLink, Network, X } from "lucide-react";
import type { Presentation, TypePresentation } from "../api/contracts";
import { useApi } from "../api/session";
import { usePresentation } from "../api/usePresentation";
import { href } from "../router/routes";
import { typeIcon } from "../shell/typeIcons";
import { Badge } from "../ui/badge";
import { buttonVariants } from "../ui/button";
import { Separator } from "../ui/separator";
import { Skeleton } from "../ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../ui/tabs";
import { entityCardSchema } from "./entityContracts";
import type { EntityCard, JsonValue } from "./entityContracts";
import { formatValue } from "./entityFormat";
import { isAbort } from "./entityRequests";

export type CardProperty = {
  readonly key: string;
  readonly label: string;
  readonly text: string;
  readonly source: string | null;
};

export function cardProperties(card: EntityCard, shown: TypePresentation | null): CardProperty[] {
  const { object } = card;
  const sourceLabel = (id: string | undefined) => id ? card.source_labels[id] ?? id : null;
  const listed: CardProperty[] = [];
  const add = (key: string, label: string, value: JsonValue | undefined, source: string | undefined) => {
    const text = formatValue(value);
    if (text === "") return;
    listed.push({ key, label, text, source: sourceLabel(source) });
  };
  const columnKeys = new Set<string>();
  for (const column of shown?.columns ?? []) {
    columnKeys.add(column.property);
    if (column.property === "name") add("name", column.label, object.name, object.name_source_id);
    else add(column.property, column.label, object.properties[column.property], object.property_sources[column.property]);
  }
  for (const property of card.definition.properties) {
    if (property.name === "name" || columnKeys.has(property.name)) continue;
    add(property.name, property.label, object.properties[property.name], object.property_sources[property.name]);
  }
  return listed;
}

export function cardConnections(card: EntityCard, presentation: Presentation | null):
  { readonly label: string; readonly count: number }[] {
  const counts = new Map<string, number>();
  for (const link of card.links) counts.set(link.type_id, (counts.get(link.type_id) ?? 0) + 1);
  const labelOf = (typeId: string) => {
    if (presentation && Object.hasOwn(presentation.link_types, typeId)) {
      const shown = presentation.link_types[typeId];
      if (shown) return shown.label;
    }
    return card.link_types.find(linkType => linkType.id === typeId)?.label ?? typeId;
  };
  return [...counts].map(([typeId, count]) => ({ label: labelOf(typeId), count }))
    .sort((left, right) => left.label < right.label ? -1 : left.label > right.label ? 1 : 0);
}

type Loaded = { readonly id: string; readonly card: EntityCard | null };

export function FloatingEntityCard({ typeId, objectId, onClose, showGraphAction = true }: {
  readonly typeId: string | null;
  readonly objectId: string | null;
  readonly onClose: () => void;
  readonly showGraphAction?: boolean | undefined;
}): JSX.Element | null {
  const client = useApi();
  const { presentation } = usePresentation();
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const closeRef = useRef(onClose);
  useEffect(() => { closeRef.current = onClose; }, [onClose]);
  const open = typeId !== null && objectId !== null;

  useEffect(() => {
    if (objectId === null) return;
    const controller = new AbortController();
    client.get(`objects/${encodeURIComponent(objectId)}`, { signal: controller.signal }).json()
      .then(raw => {
        if (!controller.signal.aborted) setLoaded({ id: objectId, card: entityCardSchema.parse(raw) });
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted && !isAbort(error)) setLoaded({ id: objectId, card: null });
      });
    return () => controller.abort();
  }, [client, objectId]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === "Escape") closeRef.current(); };
    // pointerdown, not mousedown: the graph's zoom handler cancels mousedown (Task 23 reuses this card).
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target;
      if (!(target instanceof Element) || !target.closest("[data-floating-card]")) closeRef.current();
    };
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", onPointerDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onPointerDown);
    };
  }, [open]);

  if (typeId === null || objectId === null) return null;

  const shown = presentation && Object.hasOwn(presentation.object_types, typeId)
    ? presentation.object_types[typeId] ?? null : null;
  const label = shown?.label ?? typeId;
  const color = shown?.color;
  const Icon = typeIcon(shown?.icon ?? "");
  const current = loaded?.id === objectId ? loaded : null;
  const card = current?.card ?? null;
  const loading = current === null;
  const failed = current !== null && card === null;
  const name = card?.object.name ?? label;
  const properties = card ? cardProperties(card, shown) : [];
  const connections = card ? cardConnections(card, presentation) : [];

  const skeletons = (count: number) => (
    <div className="space-y-2" aria-label="Loading entity details…">
      {Array.from({ length: count }, (_, index) => <Skeleton key={index} className="h-4 w-full" />)}
    </div>
  );
  const failure = <p className="text-sm text-muted-foreground">Failed to load entity. Try clicking the entity again.</p>;

  return createPortal(
    <div
      data-floating-card
      role="dialog"
      aria-modal="false"
      aria-label={`Entity preview: ${name} (${label})`}
      className="fixed left-16 top-[72px] z-[45] flex min-h-[250px] max-h-[480px] w-80 flex-col rounded-xl border border-border bg-card shadow-2xl shadow-black/60"
    >
      <div className="flex items-center gap-2 px-4 pt-4 pb-2">
        <Icon className="size-4 shrink-0" style={{ color }} aria-hidden="true" />
        <span className="flex-1 truncate text-sm font-semibold text-foreground">{name}</span>
        <Badge className="shrink-0" style={{ backgroundColor: color, color: "#fff", borderColor: color }}>{label}</Badge>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close entity preview card"
          className="ml-1 shrink-0 rounded p-0.5 text-muted-foreground transition-colors hover:text-foreground"
        >
          <X className="size-3.5" aria-hidden="true" />
        </button>
      </div>
      <Tabs defaultValue="Properties" className="flex min-h-0 flex-1 flex-col px-2 pb-2">
        <TabsList className="w-full shrink-0">
          <TabsTrigger value="Properties" className="min-h-9 flex-1">Properties</TabsTrigger>
          <TabsTrigger value="Connections" className="min-h-9 flex-1">Connections</TabsTrigger>
          <TabsTrigger value="Actions" className="min-h-9 flex-1">Actions</TabsTrigger>
        </TabsList>
        <TabsContent value="Properties" className="mt-1 min-h-0 flex-1 overflow-y-auto">
          <div className="max-h-[340px] px-2 py-2">
            {loading && skeletons(4)}
            {failed && failure}
            {card && properties.length > 0 && (
              <dl className="space-y-1">
                {properties.map((property, index) => (
                  <div
                    key={property.key}
                    className={index === 0
                      ? "-mx-2 flex items-baseline justify-between rounded bg-muted/60 px-2 py-1"
                      : "flex items-baseline justify-between py-0.5"}
                  >
                    <dt className="mr-2 shrink-0 text-xs text-muted-foreground">{property.label}</dt>
                    <dd className="min-w-0 text-right text-sm font-medium break-words">
                      {property.text}
                      {property.source && (
                        <span className="block text-xs font-normal text-muted-foreground">{property.source}</span>
                      )}
                    </dd>
                  </div>
                ))}
              </dl>
            )}
            {card && properties.length === 0 && <p className="text-sm text-muted-foreground">No properties recorded.</p>}
          </div>
        </TabsContent>
        <TabsContent value="Connections" className="mt-1 min-h-0 flex-1 overflow-y-auto">
          <div className="max-h-[340px] px-2 py-2">
            {loading && skeletons(3)}
            {failed && failure}
            {card && connections.length === 0 && <p className="text-sm text-muted-foreground">No connections found.</p>}
            {connections.map((connection, index) => (
              <div key={connection.label}>
                {index > 0 && <Separator className="my-2" />}
                <p className="text-xs font-medium tracking-wide text-muted-foreground">
                  {`${connection.label} (${connection.count})`}
                </p>
              </div>
            ))}
          </div>
        </TabsContent>
        <TabsContent value="Actions" className="mt-1 min-h-0 flex-1">
          <div className="flex flex-col gap-2 px-2 py-2">
            <Link to={href("entity", { typeId, objectId })} className={buttonVariants({ variant: "default" })}>
              <ExternalLink className="mr-2 size-4" aria-hidden="true" />
              Open detail page
            </Link>
            {showGraphAction && (
              <Link to={href("graph", { seed: [objectId] })} className={buttonVariants({ variant: "outline" })}>
                <Network className="mr-2 size-4" aria-hidden="true" />
                Open in Graph
              </Link>
            )}
          </div>
        </TabsContent>
      </Tabs>
    </div>,
    document.body,
  );
}
