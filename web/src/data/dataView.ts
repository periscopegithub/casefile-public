import type { ViewSnapshot } from "../copilot/viewContextContract";
import type { DataTab } from "./dataUrl";

export const DATA_TAB_LABELS: Readonly<Record<DataTab, string>> = {
  datasets: "Datasets", pipelines: "Pipelines", quality: "Quality", imports: "Imports",
};

export function dataView(tab: DataTab, focus: string | null): ViewSnapshot {
  return { view: "data", title: `Data · ${DATA_TAB_LABELS[tab]}`, object_ids: [], focus_id: focus };
}
