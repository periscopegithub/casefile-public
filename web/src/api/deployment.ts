import { createContext, useContext } from "react";
import type { Config } from "./contracts";

export const Deployment = createContext<Config | null>(null);

export function useDeployment(): Config | null {
  return useContext(Deployment);
}
