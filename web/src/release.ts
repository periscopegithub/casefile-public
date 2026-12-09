import type { Config } from "./api/contracts";

export function artifactReleaseId(): string | null {
  const value: unknown = import.meta.env.VITE_CASEFILE_RELEASE_ID;
  return typeof value === "string" && /^[a-f0-9]{64}$/.test(value) ? value : null;
}

export function releaseMatches(config: Pick<Config, "deployment_profile" | "release_id">): boolean {
  return config.deployment_profile === "local"
    || (config.release_id !== null && config.release_id === artifactReleaseId());
}
