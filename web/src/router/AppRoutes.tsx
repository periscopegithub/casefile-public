import { Component, Suspense } from "react";
import type { ReactNode } from "react";
import { Route, Routes, useLocation } from "react-router";
import { Button } from "../ui/button";
import { NotFound } from "./NotFound";
import { RouteGuard } from "./RouteGuard";
import { screenComponents, screens } from "./screens";

type BoundaryProps = { readonly resetKey: string; readonly children: ReactNode };

class RouteErrorBoundary extends Component<BoundaryProps, { readonly failed: boolean }> {
  override state = { failed: false };

  static getDerivedStateFromError() { return { failed: true }; }

  override componentDidUpdate(previous: BoundaryProps) {
    if (this.state.failed && previous.resetKey !== this.props.resetKey) this.setState({ failed: false });
  }

  override render() {
    if (!this.state.failed) return this.props.children;
    return (
      <section className="flex flex-col items-start gap-3">
        <p role="alert" className="text-sm text-foreground">This screen failed to load. Reload the page.</p>
        <Button type="button" variant="outline" onClick={() => window.location.reload()}>Reload page</Button>
      </section>
    );
  }
}

export function AppRoutes() {
  const { pathname } = useLocation();
  return (
    <RouteErrorBoundary resetKey={pathname}>
      <Suspense fallback={<p role="status" className="text-sm text-muted-foreground">Loading…</p>}>
        <Routes>
          {screens.map(screen => {
            const Screen = screenComponents[screen.name];
            return <Route key={screen.name} path={screen.path}
              element={<RouteGuard access={screen.access}><Screen /></RouteGuard>} />;
          })}
          <Route path="*" element={<NotFound />} />
        </Routes>
      </Suspense>
    </RouteErrorBoundary>
  );
}
