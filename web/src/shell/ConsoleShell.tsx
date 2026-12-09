import { Suspense } from "react";
import { LogOut } from "lucide-react";
import { useSession } from "../api/session";
import { screenComponents } from "../router/screens";
import { Button } from "../ui/button";
import { DeploymentBanner } from "./DeploymentBanner";
import { Mark } from "./FullPageNotice";

export function ConsoleShell() {
  const { config, session, signOut } = useSession();
  const OrganisationAI = screenComponents.organisationAI;
  return (
    <div className="flex h-screen flex-col bg-background text-foreground">
      <DeploymentBanner config={config} />
      <header className="flex h-14 shrink-0 items-center gap-3 border-b border-border px-4">
        <Mark className="size-6 text-primary" />
        <h1 className="flex-1 text-base font-semibold">Ontograph · AI connection console</h1>
        <Button variant="ghost" onClick={signOut}>
          <LogOut aria-hidden="true" />
          Sign out
        </Button>
      </header>
      <main id="main-content" className="min-h-0 flex-1 overflow-y-auto p-8">
        {session.ai_admin ? (
          <Suspense fallback={<p role="status">Loading…</p>}>
            <OrganisationAI />
          </Suspense>
        ) : (
          <p className="text-sm text-muted-foreground">Only an authorised AI administrator can use this console.</p>
        )}
      </main>
    </div>
  );
}
