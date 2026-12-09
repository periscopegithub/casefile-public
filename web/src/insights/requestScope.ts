import { createContext } from "react";

export const InsightsRequestScope = createContext<{
  readonly locked: boolean;
  readonly setLock: (id: string, locked: boolean) => void;
}>({ locked: false, setLock: () => {} });
