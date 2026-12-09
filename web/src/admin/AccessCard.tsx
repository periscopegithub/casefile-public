import { LockIcon } from "lucide-react";
import { useId, useMemo, useState } from "react";
import { toast } from "sonner";
import { useApi } from "../api/session";
import { GatedButton } from "../data/GatedButton";
import { Button } from "../ui/button";
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from "../ui/card";
import { Checkbox } from "../ui/checkbox";
import { checkedIds, orderedIds, sameSelection } from "./accessSelection";
import type { OrgTeam, ReplicateMode, ReplicatePreview, TeamAccessView } from "./adminContracts";
import { adminFailure, replicate, setAccess } from "./adminRequests";
import {
  ACCESS_UPDATED, NO_EXTERNAL_SOURCES, NO_OTHER_TEAMS, NO_PARENT, NO_TEAMS_BELOW, ONTOGRAPH_SEED_ID, OWN_TEAM_ROW,
  REMOVED_TEAM_LOCKED, SEED_NOTE,
} from "./adminText";
import { hasActiveDescendants } from "./orgTree";
import { ReplicateDialog } from "./ReplicateDialog";

const EMPTY_SECTION: Readonly<Record<string, string>> = { "External sources": NO_EXTERNAL_SOURCES, Teams: NO_OTHER_TEAMS };
const REPLICATE_LABELS: Readonly<Record<ReplicateMode, string>> =
  { parent: "Replicate parent", children: "Replicate all children" };

export function AccessCard({ view, root, onSaved, onConflict }: {
  readonly view: TeamAccessView; readonly root: OrgTeam | null;
  readonly onSaved: (view: TeamAccessView) => void; readonly onConflict: () => void;
}) {
  const api = useApi();
  const noteId = useId();
  const rowId = useId();
  const saved = useMemo(() => checkedIds(view), [view]);
  const [selected, setSelected] = useState<ReadonlySet<string>>(saved);
  const [busy, setBusy] = useState<"save" | "replicate" | null>(null);
  const [problem, setProblem] = useState("");
  const [review, setReview] = useState<{ readonly mode: ReplicateMode; readonly preview: ReplicatePreview } | null>(null);
  const teamId = view.team.id;
  const locked = view.team.removed;
  const dirty = !sameSelection(selected, saved);

  const toggle = (id: string, checked: boolean) => setSelected(previous => {
    const next = new Set(previous);
    if (checked) next.add(id);
    else next.delete(id);
    return next;
  });

  const save = async () => {
    setBusy("save");
    setProblem("");
    try {
      const answer = await setAccess(api, teamId, {
        expected_access_version: view.access_version, source_ids: orderedIds(view, selected),
      });
      toast.success(ACCESS_UPDATED);
      onSaved(answer);
    } catch (cause: unknown) {
      const failure = await adminFailure(cause);
      if (failure.status === 409) onConflict();
      else setProblem(failure.message);
    } finally {
      setBusy(null);
    }
  };

  const preview = async (mode: ReplicateMode) => {
    setBusy("replicate");
    setProblem("");
    try {
      setReview({ mode, preview: await replicate(api, teamId, mode) });
    } catch (cause: unknown) {
      toast.error((await adminFailure(cause)).message);
    } finally {
      setBusy(null);
    }
  };

  const replicateButton = (mode: ReplicateMode) => {
    const label = REPLICATE_LABELS[mode];
    if (locked) return <GatedButton label={label} reason={REMOVED_TEAM_LOCKED} variant="outline" />;
    if (root === null) return <Button type="button" variant="outline" disabled>{label}</Button>;
    const reason = mode === "parent"
      ? view.team.parent_id === null ? NO_PARENT : null
      : hasActiveDescendants(root, teamId) ? null : NO_TEAMS_BELOW;
    if (reason !== null) return <GatedButton label={label} reason={reason} variant="outline" />;
    return (
      <Button type="button" variant="outline" disabled={busy !== null} onClick={() => void preview(mode)}>
        {label}
      </Button>
    );
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>Data sources this Team can read</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <label className="flex items-center gap-2 text-sm">
          <Checkbox aria-label={OWN_TEAM_ROW} aria-labelledby={`${rowId}-own`} checked disabled />
          <LockIcon aria-hidden="true" className="size-3.5 text-muted-foreground" />
          <span id={`${rowId}-own`}>{OWN_TEAM_ROW}</span>
          <span className="text-muted-foreground">{view.own_source.label}</span>
        </label>
        {view.sections.map((section, sectionIndex) => (
          <section key={section.title} className="flex flex-col gap-2">
            <h3 className="text-sm font-medium">{section.title}</h3>
            {section.items.length
              ? <ul className="flex flex-col gap-1.5">
                {section.items.map((item, index) => {
                  const seed = item.id === ONTOGRAPH_SEED_ID;
                  const textId = `${rowId}-${sectionIndex}-${index}`;
                  return (
                    <li key={item.id} className="flex flex-col gap-0.5">
                      <label className="flex cursor-pointer items-center gap-2 text-sm">
                        <Checkbox aria-label={item.label} aria-labelledby={textId} checked={selected.has(item.id)}
                          disabled={locked || busy !== null} aria-describedby={seed ? noteId : undefined}
                          onCheckedChange={checked => toggle(item.id, checked)} />
                        <span id={textId}>{item.label}</span>
                      </label>
                      {seed && <p id={noteId} className="pl-6 text-xs text-muted-foreground">{SEED_NOTE}</p>}
                    </li>
                  );
                })}
              </ul>
              : <p className="text-sm text-muted-foreground">{EMPTY_SECTION[section.title] ?? NO_OTHER_TEAMS}</p>}
          </section>
        ))}
        {problem && <p role="alert" className="text-sm text-destructive">{problem}</p>}
      </CardContent>
      <CardFooter className="gap-2">
        {replicateButton("parent")}
        {replicateButton("children")}
        <Button type="button" className="ml-auto" disabled={locked || busy !== null || !dirty} onClick={() => void save()}>
          {busy === "save" ? "Saving…" : "Save access"}
        </Button>
      </CardFooter>
      {review && <ReplicateDialog teamId={teamId} mode={review.mode} preview={review.preview}
        onClose={() => setReview(null)}
        onConfirmed={answer => { setReview(null); onSaved(answer); }}
        onConflict={onConflict} />}
    </Card>
  );
}
