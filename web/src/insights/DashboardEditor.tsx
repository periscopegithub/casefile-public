import { useId, useState } from "react";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { Label } from "../ui/label";
import { dashboardPath } from "./dashboardApi";
import { dashboardDraftSchema, dashboardVersionSchema } from "./dashboardContracts";
import type { DashboardPanel, DashboardVersion, ResolvedPanel } from "./dashboardContracts";
import { DashboardPanelPicker } from "./DashboardPanelPicker";
import { MutationStatus } from "./MutationStatus";
import { useInsightsMutation } from "./useInsightsMutation";

const MAX_PANELS = 12;

export function DashboardEditor({ version, resolved, onSaved, onCancel }: {
  readonly version: DashboardVersion | null; readonly resolved: ReadonlyMap<string, ResolvedPanel>;
  readonly onSaved: (version: DashboardVersion) => void; readonly onCancel: () => void;
}) {
  const id = useId();
  const [title, setTitle] = useState(version?.title ?? "");
  const [panels, setPanels] = useState<DashboardPanel[]>(() => (version?.panels ?? []).filter(panel => resolved.has(panel.id)));
  const [picker, setPicker] = useState<{ readonly panel: DashboardPanel | null } | null>(null);
  const expectedVersion = version?.version ?? 0;
  const responseSchema = dashboardVersionSchema.refine(result => (!version || result.dashboard_id === version.dashboard_id)
    && result.version === expectedVersion + 1, "Saved dashboard does not match this request.");
  const mutation = useInsightsMutation(responseSchema, onSaved);
  const valid = dashboardDraftSchema.safeParse({ title, panels });

  function move(index: number, offset: number) {
    const next = [...panels];
    const [panel] = next.splice(index, 1);
    if (panel) {
      next.splice(index + offset, 0, panel);
      setPanels(next);
    }
  }

  function save() {
    if (!valid.success || mutation.locked) return;
    mutation.submit({
      path: version ? `${dashboardPath(version.dashboard_id)}/versions` : dashboardPath(),
      payload: version ? { ...valid.data, expected_version: version.version } : valid.data,
    });
  }

  return (
    <section aria-label="Dashboard editor" className="flex flex-col gap-4 rounded-lg border border-border bg-card p-4">
      <h2 className="text-lg font-semibold">{version ? `Edit from version ${version.version}` : "Create shared dashboard"}</h2>
      <p className="text-sm text-muted-foreground">
        {`Saving creates version ${expectedVersion + 1} from the panels shown here. Earlier versions remain unchanged.`}
      </p>
      <fieldset disabled={mutation.locked} className="flex flex-col gap-3">
        <legend className="sr-only">Dashboard content</legend>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`${id}-title`}>Dashboard title</Label>
          <Input id={`${id}-title`} value={title} maxLength={120} onChange={event => setTitle(event.target.value)} />
        </div>
        <p className="text-sm text-muted-foreground">{`${panels.length}/12 panels · displayed in this order`}</p>
        <ol className="flex flex-col gap-3">
          {panels.map((panel, index) => (
            <li key={panel.id} className="flex flex-col gap-2 rounded-md border border-border p-3">
              <div className="flex flex-col gap-1.5">
                <Label htmlFor={`${id}-panel-${panel.id}`}>{`Panel ${index + 1} title`}</Label>
                <Input id={`${id}-panel-${panel.id}`} maxLength={120} value={panel.title} onChange={event => {
                  const value = event.target.value;
                  setPanels(current => current.map(item => item.id === panel.id ? { ...item, title: value } : item));
                }} />
              </div>
              <p className="text-sm text-muted-foreground">
                {panel.kind === "graph_link" ? "Captured graph" : `Pinned run: ${panel.run_id}`}
              </p>
              <div className="flex flex-wrap gap-2">
                <Button type="button" variant="outline" size="sm" disabled={index === 0}
                  aria-label={`Move panel ${index + 1} up`} onClick={() => move(index, -1)}>Move up</Button>
                <Button type="button" variant="outline" size="sm" disabled={index === panels.length - 1}
                  aria-label={`Move panel ${index + 1} down`} onClick={() => move(index, 1)}>Move down</Button>
                <Button type="button" variant="outline" size="sm" onClick={() => setPicker({ panel })}>Replace reference</Button>
                <Button type="button" variant="outline" size="sm" onClick={() => {
                  setPanels(items => items.filter(item => item.id !== panel.id));
                  setPicker(null);
                }}>{`Remove panel ${index + 1}`}</Button>
              </div>
            </li>
          ))}
        </ol>
        <div>
          <Button type="button" variant="outline" disabled={panels.length >= MAX_PANELS || picker !== null}
            onClick={() => setPicker({ panel: null })}>Add panel</Button>
        </div>
        {picker && (
          <DashboardPanelPicker key={picker.panel?.id ?? "new"} replacement={picker.panel}
            onCancel={() => setPicker(null)} onAdd={panel => {
              setPanels(items => picker.panel ? items.map(item => item.id === panel.id ? panel : item) : [...items, panel]);
              setPicker(null);
            }} />
        )}
      </fieldset>
      <div className="flex flex-wrap gap-2">
        <Button type="button" disabled={!valid.success || mutation.locked || picker !== null} onClick={save}>
          {version ? "Save new dashboard version" : "Create dashboard"}
        </Button>
        <Button type="button" variant="outline" disabled={mutation.busy} onClick={onCancel}>Cancel editing</Button>
      </div>
      <MutationStatus {...mutation} />
      {mutation.error && !mutation.uncertain && (
        <p className="text-sm text-muted-foreground">Your draft is retained. If another person saved a newer version, cancel
          editing and reload the latest version before applying your changes.</p>
      )}
    </section>
  );
}
