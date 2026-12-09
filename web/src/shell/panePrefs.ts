export const PANE_OPEN_KEY = "ontograph:pane:open";
export const PANE_SIZE_KEY = "ontograph:pane:size";
export const SIDEBAR_PINNED_KEY = "ontograph:sidebar:pinned";
export const PANE_DEFAULT = 30;
export const PANE_MIN = 25;
export const PANE_MAX = 60;

function read(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function write(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // A throwing storage behaves as empty (D3).
  }
}

export function clampPaneSize(size: number): number {
  return Math.round(Math.min(PANE_MAX, Math.max(PANE_MIN, size)) * 10) / 10;
}

export function readPaneOpen(): boolean {
  return read(PANE_OPEN_KEY) !== "0";
}

export function writePaneOpen(open: boolean): void {
  write(PANE_OPEN_KEY, open ? "1" : "0");
}

export function readPaneSize(): number {
  const stored = read(PANE_SIZE_KEY);
  const size = stored !== null && /^\s*-?\d+(\.\d+)?\s*$/.test(stored) ? Number(stored) : Number.NaN;
  return Number.isFinite(size) ? clampPaneSize(size) : PANE_DEFAULT;
}

export function writePaneSize(size: number): void {
  write(PANE_SIZE_KEY, String(clampPaneSize(size)));
}

export function readSidebarPinned(): boolean {
  return read(SIDEBAR_PINNED_KEY) === "1";
}

export function writeSidebarPinned(pinned: boolean): void {
  write(SIDEBAR_PINNED_KEY, pinned ? "1" : "0");
}
