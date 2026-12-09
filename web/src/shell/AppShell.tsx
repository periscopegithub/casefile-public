import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Group, Panel, Separator, usePanelRef } from "react-resizable-panels";
import type { Layout, PanelSize } from "react-resizable-panels";
import { Toaster } from "sonner";
import { useSession } from "../api/session";
import { ChangesProvider } from "../api/useChanges";
import { PresentationProvider } from "../api/usePresentation";
import { ViewContextProvider } from "../copilot/viewContext";
import { AppRoutes } from "../router/AppRoutes";
import { TooltipProvider } from "../ui/tooltip";
import { CommandPalette } from "./CommandPalette";
import { ConsoleShell } from "./ConsoleShell";
import { CoPilotPane, CoPilotPaneContext } from "./CoPilotPane";
import type { CoPilotPaneState } from "./CoPilotPane";
import { DeploymentBanner } from "./DeploymentBanner";
import { EdgeRail } from "./EdgeRail";
import { Header } from "./Header";
import type { HeaderPane } from "./Header";
import {
  PANE_MAX, PANE_MIN, clampPaneSize, readPaneOpen, readPaneSize, writePaneOpen, writePaneSize,
} from "./panePrefs";
import { Sidebar } from "./Sidebar";

const COLLAPSED_AT = 0.5;
const SIZE_EPSILON = 0.05;
const PANE_ID = "copilot-pane";
const RAIL_ID = "copilot-rail";
const FOCUS_ON_OPEN = `#${PANE_ID} button[aria-label="Collapse co-pilot"]`;
const FOCUS_ON_CLOSE = `#${RAIL_ID} button[aria-label="Open co-pilot"]`;

const holdsFocus = (id: string, active: Element | null) =>
  active !== null && document.getElementById(id)?.contains(active) === true;

function useShortcut(key: "k" | "j", action: (() => void) | null) {
  const latest = useRef(action);
  useEffect(() => {
    latest.current = action;
  }, [action]);
  const enabled = action !== null;
  useEffect(() => {
    if (!enabled) return;
    function onKeyDown(event: KeyboardEvent) {
      if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== key) return;
      event.preventDefault();
      latest.current?.();
    }
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [enabled, key]);
}

function Workspace({ pane, toasterRight, onSearch }: {
  readonly pane: HeaderPane | null; readonly toasterRight: string; readonly onSearch: () => void;
}) {
  return (
    <div className="flex h-full min-h-0 min-w-0 flex-1">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col">
        <Header pane={pane} onSearch={onSearch} />
        <main id="main-content" className="min-h-0 flex-1 overflow-y-auto p-8">
          <AppRoutes />
        </main>
      </div>
      <Toaster position="bottom-right" theme="dark" offset={{ right: toasterRight, bottom: "16px" }} />
    </div>
  );
}

function TeamLayout({ onSearch }: { readonly onSearch: () => void }) {
  const [open, setOpenState] = useState(readPaneOpen);
  const [size, setSize] = useState(readPaneSize);
  const [searchRequest, setSearchRequest] = useState(0);
  const openRef = useRef(open);
  const sizeRef = useRef(size);
  const mounted = useRef(false);
  const panelRef = usePanelRef();
  const [initial] = useState(() => ({ open, size }));

  const focusLeaving = useRef(false);

  const setOpen = useCallback((next: boolean) => {
    if (openRef.current === next) return;
    focusLeaving.current = holdsFocus(openRef.current ? PANE_ID : RAIL_ID, document.activeElement);
    openRef.current = next;
    setOpenState(next);
    writePaneOpen(next);
  }, []);
  const toggle = useCallback(() => setOpen(!openRef.current), [setOpen]);
  const requestSearch = useCallback(() => setSearchRequest(count => count + 1), []);
  useShortcut("j", toggle);

  useEffect(() => {
    const handle = panelRef.current;
    if (!mounted.current) {
      mounted.current = true;
      return;
    }
    if (!handle) return;
    if (open) handle.resize(`${sizeRef.current}%`);
    else if (!handle.isCollapsed()) handle.collapse();
  }, [open, panelRef]);

  useEffect(() => {
    if (!focusLeaving.current) return;
    focusLeaving.current = false;
    const active = document.activeElement;
    const lost = active === null || active === document.body || holdsFocus(open ? RAIL_ID : PANE_ID, active);
    if (lost) document.querySelector<HTMLElement>(open ? FOCUS_ON_OPEN : FOCUS_ON_CLOSE)?.focus();
  }, [open]);

  const onPaneResize = useCallback((panelSize: PanelSize, _id: unknown, previous: PanelSize | undefined) => {
    if (previous === undefined) return;
    if (openRef.current && previous.asPercentage > COLLAPSED_AT && panelSize.asPercentage <= COLLAPSED_AT) setOpen(false);
    else if (!openRef.current && previous.asPercentage <= COLLAPSED_AT && panelSize.asPercentage > COLLAPSED_AT) setOpen(true);
  }, [setOpen]);

  const onLayoutChanged = useCallback((layout: Layout) => {
    const percent = layout.copilot;
    if (!openRef.current || percent === undefined || percent < PANE_MIN) return;
    if (Math.abs(percent - sizeRef.current) <= SIZE_EPSILON) return;
    const next = clampPaneSize(percent);
    sizeRef.current = next;
    setSize(next);
    writePaneSize(next);
  }, []);

  const pane = useMemo<CoPilotPaneState>(
    () => ({ open, size, setOpen, toggle, searchRequest, requestSearch }),
    [open, size, setOpen, toggle, searchRequest, requestSearch],
  );
  const headerPane = useMemo<HeaderPane>(() => ({ open, toggle }), [open, toggle]);

  return (
    <CoPilotPaneContext.Provider value={pane}>
      <div className="flex min-h-0 flex-1">
        <Group id="ontograph-shell" orientation="horizontal" className="min-w-0 flex-1" onLayoutChanged={onLayoutChanged}>
          <Panel id="main" minSize="40%" className="min-w-0"
            defaultSize={initial.open ? `${100 - initial.size}%` : "100%"}>
            <Workspace pane={headerPane} onSearch={onSearch}
              toasterRight={open ? `calc(${size}vw + 16px)` : "52px"} />
          </Panel>
          <Separator aria-label="Resize co-pilot pane"
            className="w-px bg-border outline-none transition-colors hover:bg-primary focus-visible:bg-primary data-[separator=active]:bg-primary" />
          <Panel id="copilot" panelRef={panelRef} collapsible collapsedSize="0%" minSize={`${PANE_MIN}%`}
            maxSize={`${PANE_MAX}%`} defaultSize={initial.open ? `${initial.size}%` : "0%"} onResize={onPaneResize}
            className="min-w-0">
            <CoPilotPane />
          </Panel>
        </Group>
        {!open && <EdgeRail />}
      </div>
    </CoPilotPaneContext.Provider>
  );
}

function ShellLayout() {
  const { config, session } = useSession();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const togglePalette = useCallback(() => setPaletteOpen(open => !open), []);
  const openPalette = useCallback(() => setPaletteOpen(true), []);
  useShortcut("k", togglePalette);
  return (
    <div className="flex h-screen flex-col bg-background text-foreground">
      <DeploymentBanner config={config} />
      {session.team !== null ? <TeamLayout onSearch={openPalette} /> : (
        <div className="flex min-h-0 flex-1">
          <Workspace pane={null} toasterRight="16px" onSearch={openPalette} />
        </div>
      )}
      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />
    </div>
  );
}

function ShellBody() {
  const { config } = useSession();
  return config.deployment_profile === "preproduction_console" ? <ConsoleShell /> : <ShellLayout />;
}

export function AppShell() {
  return (
    <ViewContextProvider>
      <ChangesProvider>
        <PresentationProvider>
          <TooltipProvider delay={200}>
            <ShellBody />
          </TooltipProvider>
        </PresentationProvider>
      </ChangesProvider>
    </ViewContextProvider>
  );
}
