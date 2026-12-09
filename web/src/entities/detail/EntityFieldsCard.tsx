import { useMemo, useState } from "react";
import type { Presentation } from "../../api/contracts";
import { Button } from "../../ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "../../ui/card";
import { cn } from "../../lib/utils";
import type { EntityDetail } from "./detailContracts";
import { canUse, fieldsModel, hasMore, visibleRows } from "./fieldRows";
import type { FieldGroup, FieldRow } from "./fieldRows";

const HEAD = "py-1 pr-2 text-left text-xs font-medium text-muted-foreground";
const COLUMNS = 6;

function GroupRows({ group, expanded, onToggle, onUse }: {
  readonly group: FieldGroup;
  readonly expanded: boolean;
  readonly onToggle: () => void;
  readonly onUse: (row: FieldRow) => void;
}) {
  const rows = visibleRows(group, expanded);
  const more = hasMore(group);
  return (
    <>
      {rows.map((row, index) => {
        const last = index === rows.length - 1 && !more;
        return (
          <tr key={row.key} data-row={row.key} data-property={group.property}
            data-primary={row.primary ? "true" : undefined}
            className={cn(row.primary && "bg-muted/30", last ? "border-b-2 border-border" : "border-b border-border/30")}>
            <td className="py-1.5 pr-2 align-top">
              {index === 0 && <span className="font-medium">{group.label}</span>}
            </td>
            <td data-conflict={row.conflict ? "true" : undefined}
              className={cn("py-1.5 pr-2 align-top break-words", row.conflict && "text-amber-500")}>
              {row.text}
            </td>
            <td className="py-1.5 pr-2 align-top break-words text-muted-foreground">{row.source}</td>
            <td className="py-1.5 pr-2 align-top whitespace-nowrap text-muted-foreground">{row.sourceDate}</td>
            <td className="py-1.5 pr-2 align-top text-muted-foreground">{row.security}</td>
            <td className="py-1 align-top text-right">
              {canUse(row) && (
                <Button variant="ghost" size="xs" aria-label={`Use this value for ${group.label}: ${row.text}`}
                  onClick={() => onUse(row)}>
                  Use this value
                </Button>
              )}
            </td>
          </tr>
        );
      })}
      {more && (
        <tr className="border-b-2 border-border">
          <td colSpan={COLUMNS} className="py-1 text-center">
            <Button variant="ghost" size="sm" onClick={onToggle}
              aria-label={expanded ? `Show fewer values for ${group.label}`
                : `Show all ${group.rows.length} values for ${group.label}`}>
              {expanded ? "Show less" : `Show all (${group.rows.length})`}
            </Button>
          </td>
        </tr>
      )}
    </>
  );
}

export function EntityFieldsCard({ detail, presentation, onUse }: {
  readonly detail: EntityDetail;
  readonly presentation: Presentation | null;
  readonly onUse: (group: FieldGroup, row: FieldRow) => void;
}) {
  const typeId = detail.object.type_id;
  const shown = presentation && Object.hasOwn(presentation.object_types, typeId)
    ? presentation.object_types[typeId] ?? null : null;
  const model = useMemo(() => fieldsModel(detail, shown), [detail, shown]);
  const [expanded, setExpanded] = useState<Readonly<Record<string, boolean>>>({});
  const [allExpanded, setAllExpanded] = useState(false);

  const toggleAll = () => {
    const next = !allExpanded;
    setAllExpanded(next);
    setExpanded(Object.fromEntries(model.groups.map(group => [group.property, next])));
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>Details</CardTitle>
      </CardHeader>
      <CardContent>
        {model.groups.length === 0 ? <p className="text-sm text-muted-foreground">No properties recorded.</p> : (
          <>
            <div className="mb-2">
              <Button variant="ghost" size="sm" onClick={toggleAll}
                aria-label={allExpanded ? "Collapse all property groups" : "Expand all property groups"}>
                {allExpanded ? "Collapse all" : "Expand all"}
              </Button>
            </div>
            <table aria-label="Entity details" className="w-full table-fixed text-sm">
              <colgroup>
                <col className="w-[14%]" />
                <col className="w-[24%]" />
                <col className="w-[20%]" />
                <col className="w-[16%]" />
                <col className="w-[10%]" />
                <col className="w-[16%]" />
              </colgroup>
              <thead>
                <tr>
                  <th className={HEAD}>Property</th>
                  <th className={HEAD}>Value</th>
                  <th className={HEAD}>Source</th>
                  <th className={HEAD}>Source date</th>
                  <th className={HEAD}>Security</th>
                  <th className={HEAD}><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {model.groups.map(group => (
                  <GroupRows key={group.property} group={group} expanded={expanded[group.property] ?? false}
                    onToggle={() => setExpanded(previous =>
                      ({ ...previous, [group.property]: !(previous[group.property] ?? false) }))}
                    onUse={row => onUse(group, row)} />
                ))}
              </tbody>
            </table>
          </>
        )}
        {model.notes !== "" && (
          <div className="mt-4">
            <span className="text-sm font-medium text-muted-foreground">Notes</span>
            <p className="mt-1 text-sm text-muted-foreground">{model.notes}</p>
          </div>
        )}
        {model.properties.length > 0 && (
          <div className="mt-4">
            <span className="text-sm font-medium text-muted-foreground">Properties</span>
            <dl aria-label="Properties" className="mt-1 grid grid-cols-[140px_1fr] gap-x-4 gap-y-2">
              {model.properties.map(pair => (
                <div key={pair.key} className="contents">
                  <dt className="text-sm text-muted-foreground">{pair.key}</dt>
                  <dd className="text-sm break-words">{pair.text}</dd>
                </div>
              ))}
            </dl>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
