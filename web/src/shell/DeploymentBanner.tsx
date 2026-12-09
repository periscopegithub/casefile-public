import type { Config } from "../api/contracts";

export function DeploymentBanner({ config }: { readonly config: Config }) {
  if (config.deployment_profile === "local") return null;
  return (
    <div role="note" className="shrink-0 border-b border-border bg-secondary px-4 py-1.5 text-center text-xs font-medium text-secondary-foreground">
      Pre-production · Synthetic data · Mac-backed
    </div>
  );
}
