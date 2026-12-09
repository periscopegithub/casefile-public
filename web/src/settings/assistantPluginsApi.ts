import type { KyInstance } from "ky";
import { z } from "zod";

const pluginSchema = z.object({
  id: z.string(), plugin: z.string(), role: z.string(), mandatory: z.boolean(), version: z.string(),
  description: z.string(), services: z.array(z.string()), requires: z.array(z.string()),
});
const pluginControlsSchema = z.object({
  scope: z.string().regex(/^[a-f0-9]{64}$/), revision: z.number().int().nonnegative(),
  choices: z.array(z.object({ id: z.string(), enabled: z.boolean() })),
  queued: z.number().int().nonnegative(), running: z.number().int().nonnegative(),
  saved_switches_out_of_scope: z.boolean().optional(),
});
export const assistantPluginsSchema = z.object({
  profile: z.string(), description: z.string(), prompt_version: z.string(),
  modes: z.array(z.string()), tools: z.array(z.string()), plugins: z.array(pluginSchema), disabled: z.array(z.string()),
  controls: pluginControlsSchema.optional(),
});
export type AssistantPlugins = z.infer<typeof assistantPluginsSchema>;
export type PluginsState = { readonly kind: "none" } | { readonly kind: "ready"; readonly tree: AssistantPlugins }
  | { readonly kind: "error"; readonly message: string; readonly retry: boolean };

export type PluginChange = {
  readonly id: string; readonly enabled: boolean; readonly expected_scope: string; readonly expected_revision: number;
};

export type PluginRevision = Pick<PluginChange, "expected_scope" | "expected_revision">;

export function responseStatus(cause: unknown): number {
  return typeof cause === "object" && cause !== null && "response" in cause && cause.response instanceof Response
    ? cause.response.status : 0;
}

export async function clearOldAssistantSwitches(api: KyInstance, revision: PluginRevision,
  signal: AbortSignal): Promise<AssistantPlugins> {
  return assistantPluginsSchema.parse(await api.post("personal-ai/plugins/clear-old", { json: revision, signal }).json());
}

export async function switchAssistantPlugin(api: KyInstance, change: PluginChange,
  signal: AbortSignal): Promise<AssistantPlugins> {
  return assistantPluginsSchema.parse(await api.post("personal-ai/plugins/switch", { json: change, signal }).json());
}

export async function loadAssistantPlugins(api: KyInstance, signal: AbortSignal | null = null): Promise<PluginsState> {
  try {
    return { kind: "ready", tree: assistantPluginsSchema.parse(await api.get("personal-ai/plugins", { signal }).json()) };
  } catch (cause: unknown) {
    if ([401, 403, 404].includes(responseStatus(cause))) return { kind: "none" };
    if (cause instanceof z.ZodError) return { kind: "error", retry: false,
      message: "The assistant plugin list could not be read. Reload the page; if it still fails, check the plugins in the deployment profile." };
    if (signal?.aborted) throw cause;
    return { kind: "error", message: "The assistant plugin list could not be loaded.", retry: true };
  }
}
