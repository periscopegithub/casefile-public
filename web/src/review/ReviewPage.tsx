import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQueryStates } from "nuqs";
import { useChanges } from "../api/useChanges";
import { usePresentation } from "../api/usePresentation";
import { useViewContext } from "../copilot/viewContext";
import { routeTabs } from "../router/routes";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../ui/tabs";
import { ActivityLogTab } from "./ActivityLogTab";
import { NotesTab } from "./NotesTab";
import { QueueList } from "./QueueList";
import type { WorkspaceProposal } from "./reviewContracts";
import { ReviewDrawer } from "./ReviewDrawer";
import { evidenceTitles, objectNames } from "./reviewFormat";
import { isQueueTab, REVIEW_URL_OPTIONS, reviewParsers } from "./reviewUrl";
import type { ReviewTab } from "./reviewUrl";
import { reviewView } from "./reviewView";
import { TasksTab } from "./TasksTab";
import { useQueueLookup, useReviewQueue } from "./useReviewQueue";
import { DETAILS_FAILED, useReviewWorkspace } from "./useReviewWorkspace";

const RELOAD_DELAY_MS = 500;

const TAB_LABELS: Readonly<Record<ReviewTab, string>> = {
  awaiting: "Awaiting my approval",
  mine: "My proposals",
  all: "All visible",
  tasks: "Tasks",
  notes: "Notes",
  activity: "Activity log",
};

const reviewTabs: readonly string[] = routeTabs.review;
const isReviewTab = (value: unknown): value is ReviewTab => typeof value === "string" && reviewTabs.includes(value);

export function ReviewPage() {
  const [url, setUrl] = useQueryStates(reviewParsers, REVIEW_URL_OPTIONS);
  const { tab, proposal } = url;
  const queueTab = isQueueTab(tab) ? tab : null;
  const queue = useReviewQueue(queueTab);
  const details = useReviewWorkspace();
  const { presentation } = usePresentation();
  const known = queue.items.find(item => item.id === proposal);
  const lookup = useQueueLookup(queue.status === "ready" ? proposal : "", known, queue.version);

  const reloadQueue = queue.reload, reloadWorkspace = details.reload;
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const schedule = useCallback(() => {
    if (timer.current !== null) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      timer.current = null;
      reloadQueue();
      reloadWorkspace();
    }, RELOAD_DELAY_MS);
  }, [reloadQueue, reloadWorkspace]);
  useEffect(() => () => { if (timer.current !== null) clearTimeout(timer.current); }, []);
  useChanges({ onChange: entry => { if (entry.topics.includes("workspace")) schedule(); }, onRestart: schedule });

  const workspace = details.workspace;
  const proposals = useMemo(() => new Map<string, WorkspaceProposal>(
    (workspace?.proposals ?? []).map(item => [item.id, item])), [workspace]);
  const names = useMemo(() => objectNames(workspace), [workspace]);
  const titles = useMemo(() => evidenceTitles(workspace), [workspace]);
  useViewContext(useMemo(() => reviewView(tab, queue.items, proposals, proposal),
    [tab, queue.items, proposals, proposal]));

  const chooseTab = (value: unknown) => {
    if (isReviewTab(value) && value !== tab) void setUrl({ tab: value, proposal: null });
  };
  const close = () => { void setUrl({ proposal: null }); };
  const decided = (id: string) => {
    queue.drop(id);
    void setUrl({ proposal: null }, { history: "replace" });
    reloadQueue();
    reloadWorkspace();
  };

  const drawerItem = known ?? lookup.item;
  const drawerLookup = known ? "found" : queue.status === "error" ? "error"
    : lookup.status === "idle" ? "loading" : lookup.status;
  const open = queueTab !== null && proposal !== "";

  const drawerId = open && drawerLookup === "found" ? drawerItem?.id ?? "" : "";
  const absent = drawerId !== "" && workspace !== null && !proposals.has(drawerId);
  const retried = useRef("");
  const [unloaded, setUnloaded] = useState("");
  useEffect(() => {
    if (!absent) {
      if (workspace !== null) retried.current = "";
      return;
    }
    if (retried.current !== drawerId) {
      retried.current = drawerId;
      reloadWorkspace();
    } else {
      setUnloaded(drawerId);
    }
  }, [absent, drawerId, workspace, reloadWorkspace]);
  const detailsError = details.error || (absent && unloaded === drawerId ? DETAILS_FAILED : "");
  const retryDetails = () => {
    setUnloaded("");
    reloadWorkspace();
  };

  return (
    <section className="flex flex-col gap-6">
      <div className="flex flex-col gap-1">
        <h1 className="text-xl font-semibold">Review</h1>
        <p className="text-sm text-muted-foreground">
          Approve or reject proposed changes, and follow tasks, notes and activity.
        </p>
      </div>
      <Tabs value={tab} onValueChange={chooseTab}>
        <TabsList>
          {routeTabs.review.map(name => <TabsTrigger key={name} value={name}>{TAB_LABELS[name]}</TabsTrigger>)}
        </TabsList>
        {routeTabs.review.map(name => (
          <TabsContent key={name} value={name} className="mt-4">
            {name !== tab ? null : queueTab !== null ? (
              <div className={open ? "grid grid-cols-[minmax(0,1fr)_420px] gap-6" : "flex flex-col"}>
                <QueueList tab={queueTab} items={queue.items} status={queue.status} error={queue.error}
                  more={queue.more} paging={queue.paging} openId={proposal}
                  onOpen={id => { void setUrl({ proposal: id }); }} onLoadMore={queue.loadMore} onRetry={reloadQueue} />
                {open && (
                  <ReviewDrawer item={drawerItem} lookup={drawerLookup}
                    proposal={drawerItem ? proposals.get(drawerItem.id) ?? null : null}
                    workspaceError={detailsError} names={names} titles={titles} presentation={presentation}
                    onClose={close} onRetry={retryDetails} onDecided={decided} onRefused={reloadQueue} />
                )}
              </div>
            ) : name === "tasks" ? (
              <TasksTab workspace={workspace} error={details.error} onRetry={reloadWorkspace} />
            ) : name === "notes" ? (
              <NotesTab workspace={workspace} error={details.error} onRetry={reloadWorkspace} onSaved={reloadWorkspace} />
            ) : (
              <ActivityLogTab workspace={workspace} error={details.error} onRetry={reloadWorkspace} />
            )}
          </TabsContent>
        ))}
      </Tabs>
    </section>
  );
}
