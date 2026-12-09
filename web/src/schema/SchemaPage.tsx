import { useMemo } from "react";
import { useViewContext } from "../copilot/viewContext";
import { routeTabs } from "../router/routes";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../ui/tabs";
import { ActionTypesTab } from "./ActionTypesTab";
import { useSchemaUrl } from "./schemaUrl";
import type { SchemaTab } from "./schemaUrl";
import { SCHEMA_TAB_LABELS, schemaView } from "./schemaView";
import { TypesTab } from "./TypesTab";

const schemaTabs: readonly string[] = routeTabs.schema;
const isSchemaTab = (value: unknown): value is SchemaTab => typeof value === "string" && schemaTabs.includes(value);

export function SchemaPage() {
  const [url, setUrl] = useSchemaUrl();
  const { tab, kind, type, action } = url;
  useViewContext(useMemo(() => schemaView({ tab, kind, type, action }), [tab, kind, type, action]));

  const chooseTab = (value: unknown) => {
    if (isSchemaTab(value) && value !== url.tab) setUrl({ tab: value, kind: null, type: null, action: null });
  };

  return (
    <section className="flex flex-col gap-6">
      <h1 className="text-xl font-semibold">Schema</h1>
      <Tabs value={url.tab} onValueChange={chooseTab}>
        <TabsList>
          {routeTabs.schema.map(name => <TabsTrigger key={name} value={name}>{SCHEMA_TAB_LABELS[name]}</TabsTrigger>)}
        </TabsList>
        {routeTabs.schema.map(name => (
          <TabsContent key={name} value={name} className="mt-4">
            {name !== url.tab ? null : name === "types" ? <TypesTab /> : <ActionTypesTab />}
          </TabsContent>
        ))}
      </Tabs>
    </section>
  );
}
