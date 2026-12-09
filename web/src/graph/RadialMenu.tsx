import { useEffect } from "react";
import { Eye, Minimize2, Network, Pin, PinOff, Trash2 } from "lucide-react";
import type { GraphNode } from "./graphModel";

const RADIUS = 60;
const BUTTON_SIZE = 36;

const ACTIONS = [
  { key: "expand", angle: -90, Icon: Network, label: "Expand" },
  { key: "view", angle: -18, Icon: Eye, label: "View" },
  { key: "pin", angle: 54, Icon: Pin, label: "Pin" },
  { key: "remove", angle: 126, Icon: Trash2, label: "Remove" },
  { key: "collapse", angle: 198, Icon: Minimize2, label: "Collapse" },
] as const;

type Action = (typeof ACTIONS)[number]["key"];

export function RadialMenu({ node, position, onExpand, onCollapse, onView, onPin, onRemove, onClose }: {
  readonly node: GraphNode | null; readonly position: { x: number; y: number } | null;
  readonly onExpand: (node: GraphNode) => void; readonly onCollapse: (node: GraphNode) => void;
  readonly onView: (node: GraphNode) => void; readonly onPin: (node: GraphNode) => void;
  readonly onRemove: (node: GraphNode) => void; readonly onClose: () => void;
}) {
  const open = node !== null && position !== null;
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    // pointerdown, not mousedown: the canvas zoom handler stops mousedown from reaching the document.
    const onPointerDown = (event: PointerEvent) => {
      if (!(event.target instanceof Element) || !event.target.closest("[data-radial-menu]")) onClose();
    };
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", onPointerDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onPointerDown);
    };
  }, [open, onClose]);

  if (!node || !position) return null;
  const isPinned = node.fx !== null && node.fx !== undefined;
  const margin = RADIUS + BUTTON_SIZE;
  const cx = Math.max(margin, Math.min(position.x, window.innerWidth - margin));
  const cy = Math.max(margin, Math.min(position.y, window.innerHeight - margin));
  const run = (key: Action) => {
    if (key === "expand") onExpand(node);
    else if (key === "view") onView(node);
    else if (key === "pin") onPin(node);
    else if (key === "remove") onRemove(node);
    else onCollapse(node);
  };

  return (
    <div data-radial-menu role="menu" aria-label={`Actions for ${node.label}`}
      className="pointer-events-none fixed inset-0 z-50" style={{ left: 0, top: 0 }}>
      <div className="pointer-events-none absolute size-8 rounded-full bg-slate-600/30"
        style={{ left: cx - 16, top: cy - 16 }} />
      {ACTIONS.map(({ key, angle, Icon, label }) => {
        const rad = (angle * Math.PI) / 180;
        const x = cx + RADIUS * Math.cos(rad) - BUTTON_SIZE / 2;
        const y = cy + RADIUS * Math.sin(rad) - BUTTON_SIZE / 2;
        const unpin = key === "pin" && isPinned;
        const ActionIcon = unpin ? PinOff : Icon;
        const name = unpin ? "Unpin" : label;
        return (
          <button key={key} type="button" role="menuitem" data-action={key} title={name} aria-label={name}
            className="pointer-events-auto absolute flex items-center justify-center rounded-full border border-slate-600 bg-slate-800 text-white transition-colors hover:bg-slate-700"
            style={{ left: x, top: y, width: BUTTON_SIZE, height: BUTTON_SIZE }}
            onClick={() => run(key)}>
            <ActionIcon className="size-4" />
          </button>
        );
      })}
    </div>
  );
}
