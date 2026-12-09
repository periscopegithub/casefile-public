import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router";
import { useSession } from "../api/session";
import { NotFound } from "./NotFound";
import { routes } from "./routes";
import type { Access } from "./screens";

function TeamNotice() {
  return <p role="alert" className="text-sm text-foreground">Ask a system admin to assign you to a Team.</p>;
}

export function RouteGuard({ access, children }: { readonly access: Access; readonly children: ReactNode }) {
  const { session } = useSession();
  const { pathname } = useLocation();
  if (access === "admin" && !session.user.is_admin) return <NotFound />;
  if (access === "aiAdmin" && !session.ai_admin) return <NotFound />;
  if (access === "team" && session.team === null) {
    return pathname === routes.dashboard ? <Navigate to={routes.orgChart} replace /> : <TeamNotice />;
  }
  return <>{children}</>;
}
