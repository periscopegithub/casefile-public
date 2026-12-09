import type { TypeGroup } from "../shell/navigation";
import { typeIcon } from "../shell/typeIcons";
import { Tabs, TabsList, TabsTrigger } from "../ui/tabs";

export function EntityTypeTabs({ groups, value, onChange }: {
  readonly groups: readonly TypeGroup[];
  readonly value: string;
  readonly onChange: (type: string) => void;
}) {
  return (
    <Tabs value={value} onValueChange={next => { if (typeof next === "string" && next !== value) onChange(next); }}>
      <TabsList variant="line" aria-label="Entity types" className="h-auto! w-full flex-wrap justify-start gap-x-0 gap-y-1">
        {groups.map((group, index) => (
          <div key={group.category} className="flex w-full flex-wrap items-center gap-x-0">
            <span role="presentation" className={`block w-full text-[10px] font-semibold tracking-widest text-muted-foreground uppercase ${index === 0 ? "mb-1" : "mt-3 mb-1"}`}>
              {group.heading}
            </span>
            {group.types.map(({ id, presentation }) => {
              const Icon = typeIcon(presentation.icon);
              return (
                <TabsTrigger key={id} value={id} className="flex-initial">
                  <Icon className="size-4" style={{ color: presentation.color }} aria-hidden="true" />
                  {presentation.label}
                </TabsTrigger>
              );
            })}
          </div>
        ))}
      </TabsList>
    </Tabs>
  );
}
