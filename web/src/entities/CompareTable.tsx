import type { JSX } from "react";
import { Link } from "react-router";
import type { Presentation } from "../api/contracts";
import { cn } from "../lib/utils";
import { href } from "../router/routes";
import { typeIcon } from "../shell/typeIcons";
import { Badge } from "../ui/badge";
import type { CompareMany, CompareRow } from "./entityContracts";
import { formatValue } from "./entityFormat";

const LABEL_COLUMN = "sticky left-0 z-10 w-40 min-w-40 max-w-40 bg-card p-2";

export function typeLook(presentation: Presentation | null, typeId: string) {
  const shown = presentation && Object.hasOwn(presentation.object_types, typeId)
    ? presentation.object_types[typeId] ?? null : null;
  return { label: shown?.label ?? typeId, color: shown?.color, Icon: typeIcon(shown?.icon ?? "") };
}

function differs(row: CompareRow): boolean {
  const texts = new Set(row.values.flatMap(value => value === null ? [] : [formatValue(value.value)]));
  return texts.size > 1;
}

export function CompareTable({ result, presentation }: {
  readonly result: CompareMany;
  readonly presentation: Presentation | null;
}): JSX.Element {
  return (
    <div className="overflow-x-auto rounded-lg border border-border">
      <table aria-label="Entity comparison table" className="w-full border-collapse">
        <thead>
          <tr className="border-b border-border">
            <th className={LABEL_COLUMN} />
            {result.objects.map(object => {
              const { label, color, Icon } = typeLook(presentation, object.type_id);
              return (
                <th key={object.id} scope="col" className="min-w-[180px] p-2 text-left align-bottom">
                  <div className="flex flex-col gap-1">
                    <div className="flex items-center gap-1.5">
                      <Icon className="size-4 shrink-0" style={{ color }} aria-hidden="true" />
                      <Badge
                        aria-label={`Entity type: ${label}`}
                        style={color ? { backgroundColor: `${color}1a`, color } : undefined}
                        variant={color ? "default" : "secondary"}
                      >
                        {label}
                      </Badge>
                    </div>
                    <Link
                      to={href("entity", { typeId: object.type_id, objectId: object.id })}
                      className="text-sm font-semibold text-foreground hover:underline"
                    >
                      {object.name}
                    </Link>
                  </div>
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {result.rows.map(row => {
            const different = differs(row);
            return (
              <tr key={row.property} className="border-b border-border last:border-b-0">
                <th scope="row" className={cn(LABEL_COLUMN, "text-left text-xs font-semibold text-muted-foreground")}>
                  {row.label}
                </th>
                {row.values.map((value, index) => (
                  <td
                    key={result.objects[index]?.id ?? index}
                    className={cn("min-w-[180px] p-2 align-top text-sm", different && "bg-primary/8")}
                    data-differs={different ? "true" : undefined}
                  >
                    {value !== null && formatValue(value.value) !== "" && (
                      <>
                        <div>{formatValue(value.value)}</div>
                        <div className="text-xs text-muted-foreground">
                          {value.source_label}{value.source_date ? ` · ${value.source_date}` : ""}
                        </div>
                      </>
                    )}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
