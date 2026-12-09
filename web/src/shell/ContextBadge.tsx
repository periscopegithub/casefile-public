import { useCurrentView } from "../copilot/viewContext";
import { viewBadgeText } from "../copilot/viewContextContract";
import { Badge } from "../ui/badge";

export function ContextBadge() {
  const view = useCurrentView();
  if (!view) return null;
  const text = viewBadgeText(view);
  return <Badge variant="outline" aria-label={`Co-pilot context: ${text}`}>{text}</Badge>;
}
