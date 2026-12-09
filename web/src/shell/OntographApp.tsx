import { BrowserRouter } from "react-router";
import { NuqsAdapter } from "nuqs/adapters/react-router/v7";
import { AppShell } from "./AppShell";
import { DesktopGuard } from "./DesktopGuard";
import { SessionProvider } from "./SessionProvider";

export function OntographApp() {
  return (
    <DesktopGuard>
      <SessionProvider>
        <BrowserRouter>
          <NuqsAdapter>
            <AppShell />
          </NuqsAdapter>
        </BrowserRouter>
      </SessionProvider>
    </DesktopGuard>
  );
}
