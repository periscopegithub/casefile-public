import { useSession } from "../api/session";
import { useViewContext } from "../copilot/viewContext";
import type { ViewSnapshot } from "../copilot/viewContextContract";
import { OrganisationAI } from "./OrganisationAI";

const view: ViewSnapshot = { view: "settings.ai", title: "Organisation AI" };

export function OrganisationAIPage() {
  const { token, session } = useSession();
  useViewContext(view);
  return <OrganisationAI token={token} accountId={session.user.staff_id} />;
}
