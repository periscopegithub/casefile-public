import { useMemo } from "react";
import { useViewContext } from "../copilot/viewContext";
import { routeTabs } from "../router/routes";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../ui/tabs";
import { DatasetsTab } from "./DatasetsTab";
import { dataFocus, useDataUrl } from "./dataUrl";
import type { DataTab } from "./dataUrl";
import { DATA_TAB_LABELS, dataView } from "./dataView";
import { ImportsTab } from "./ImportsTab";
import { PipelinesTab } from "./PipelinesTab";
import { QualityTab } from "./QualityTab";
import { useCurrentVersion } from "./useCurrentVersion";

const dataTabs: readonly string[] = routeTabs.data;
const isDataTab = (value: unknown): value is DataTab => typeof value === "string" && dataTabs.includes(value);

export function DataPage() {
  const [url, setUrl] = useDataUrl();
  const current = useCurrentVersion();
  const focus = dataFocus(url);
  useViewContext(useMemo(() => dataView(url.tab, focus), [url.tab, focus]));

  const chooseTab = (value: unknown) => {
    if (isDataTab(value) && value !== url.tab) setUrl({ tab: value, revision: null, pipeline: null });
  };

  return (
    <section className="flex flex-col gap-6">
      <div className="flex flex-col gap-1">
        <h1 className="text-xl font-semibold">Data</h1>
        <p className="text-sm text-muted-foreground">
          Upload source files, shape them with pipelines, check their quality and review each revision before it reaches the
          graph.
        </p>
      </div>
      <Tabs value={url.tab} onValueChange={chooseTab}>
        <TabsList>
          {routeTabs.data.map(name => <TabsTrigger key={name} value={name}>{DATA_TAB_LABELS[name]}</TabsTrigger>)}
        </TabsList>
        {routeTabs.data.map(name => (
          <TabsContent key={name} value={name} className="mt-4">
            {name !== url.tab ? null
              : name === "datasets" ? <DatasetsTab current={current} />
                : name === "pipelines" ? <PipelinesTab />
                  : name === "quality" ? <QualityTab current={current} />
                    : <ImportsTab current={current} />}
          </TabsContent>
        ))}
      </Tabs>
    </section>
  );
}
