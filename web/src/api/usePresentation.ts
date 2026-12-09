import { createContext, createElement, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { api, errorMessage } from "./client";
import { presentationSchema } from "./contracts";
import type { Presentation } from "./contracts";
import { SessionContext } from "./session";
import { useChanges } from "./useChanges";

export type PresentationState = { readonly presentation: Presentation | null; readonly error: string };

const EMPTY: PresentationState = { presentation: null, error: "" };
const PresentationContext = createContext<PresentationState>(EMPTY);

export function PresentationProvider({ children }: { readonly children: ReactNode }) {
  const signedIn = useContext(SessionContext);
  const token = signedIn?.token ?? "";
  const enabled = signedIn !== null && signedIn.session.team !== null
    && signedIn.config.deployment_profile !== "preproduction_console";
  const [state, setState] = useState<PresentationState>(EMPTY);
  const [generation, setGeneration] = useState(0);
  const reload = useCallback(() => setGeneration(value => value + 1), []);
  useChanges(useMemo(() => ({
    onChange: entry => { if (entry.topics.includes("types")) reload(); },
    onRestart: reload,
  }), [reload]));
  useEffect(() => { setState(EMPTY); }, [token, enabled]);
  useEffect(() => {
    if (!token || !enabled) return;
    const controller = new AbortController();
    api(token).get("presentation", { signal: controller.signal }).json()
      .then(raw => { if (!controller.signal.aborted) setState({ presentation: presentationSchema.parse(raw), error: "" }); })
      .catch(async (cause: unknown) => {
        const message = await errorMessage(cause);
        if (!controller.signal.aborted) setState(previous => ({ presentation: previous.presentation, error: message }));
      });
    return () => controller.abort();
  }, [token, enabled, generation]);
  return createElement(PresentationContext.Provider, { value: state }, children);
}

export function usePresentation(): PresentationState {
  return useContext(PresentationContext);
}
