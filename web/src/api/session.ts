import { createContext, useContext, useMemo } from "react";
import type { KyInstance } from "ky";
import { api } from "./client";
import type { Config, Session } from "./contracts";

export type SignedIn = {
  readonly config: Config;
  readonly token: string;
  readonly session: Session;
  readonly signOut: () => void;
  readonly refresh: () => void;
};

export const SessionContext = createContext<SignedIn | null>(null);

export function useSession(): SignedIn {
  const signedIn = useContext(SessionContext);
  if (!signedIn) throw new Error("useSession needs SessionProvider");
  return signedIn;
}

export function useApi(): KyInstance {
  const { token } = useSession();
  return useMemo(() => api(token), [token]);
}
