import { useContext } from "react";
import { z } from "zod";
import { Deployment } from "../api/deployment";
import { personalLocationAllowed } from "../personalAI";

export function useAITransportAllowed(): boolean {
  const config = useContext(Deployment);
  if (typeof window === "undefined") return false;
  return config?.deployment_profile === "preproduction"
    ? window.location.protocol === "https:" : personalLocationAllowed(window.location);
}

const consoleURLSchema = z.string().url().refine(value => {
  const url = new URL(value);
  return url.protocol === "http:" && url.hostname === "127.0.0.1" && !url.username && !url.password
    && !url.search && !url.hash && url.pathname === "/";
});

export function MacConnectionInstructions({ url }: { readonly url: string | null | undefined }) {
  const link = consoleURLSchema.safeParse(url);
  return (
    <div className="flex flex-col gap-2 rounded-lg border border-border bg-muted/40 p-4 text-sm">
      <h3 className="text-base font-semibold">Connect on this Mac</h3>
      <p>
        Open the connection console directly on the Mac running this deployment. Sign in there with the same authorised
        Ontograph administrator account, then connect ChatGPT.
      </p>
      {link.success
        ? <p><a className="text-primary underline underline-offset-4" href={link.data} target="_blank"
          rel="noopener noreferrer">Connect on this Mac (opens the local console)</a></p>
        : <p>Ask the operator for the local console address on the backend Mac.</p>}
      <p>
        If you are using another computer, complete this step on the backend Mac. Return here afterwards; status updates
        automatically. After reconnecting, test the connection before asking questions.
      </p>
    </div>
  );
}
