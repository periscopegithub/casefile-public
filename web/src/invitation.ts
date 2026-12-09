import { z } from "zod";

const credentialsSchema = z.object({
  access_token: z.string().min(1).max(8192).regex(/^[A-Za-z0-9._~-]+$/),
  refresh_token: z.string().min(1).max(8192).regex(/^[A-Za-z0-9._~-]+$/),
  type: z.enum(["invite", "recovery"]),
});
export type InvitationCredentials = Readonly<z.infer<typeof credentialsSchema>>;
export type InvitationLink =
  | { readonly kind: "none" }
  | { readonly kind: "invalid" }
  | { readonly kind: "valid"; readonly credentials: InvitationCredentials };
const authKeys = ["access_token", "refresh_token", "type", "token", "token_hash", "code",
  "provider_token", "provider_refresh_token", "error", "error_code", "error_description",
  "expires_in", "expires_at", "token_type"] as const;

/** Synchronous boundary: scrub even rejected callbacks before returning anything. */
export function captureInvitation(browser: {
  readonly href: string; readonly replace: (url: string) => void;
}): InvitationLink {
  const url = new URL(browser.href);
  const fragment = new URLSearchParams(url.hash.slice(1));
  const fragmentAuth = authKeys.some(key => fragment.has(key));
  const queryAuth = authKeys.some(key => key !== "type" && url.searchParams.has(key))
    || (fragmentAuth && url.searchParams.has("type"));
  if (!queryAuth && !fragmentAuth) return { kind: "none" };
  for (const key of authKeys) url.searchParams.delete(key);
  url.hash = "";
  browser.replace(url.pathname + url.search);
  if (queryAuth || url.pathname !== "/" || browser.href.length > 32768
    || authKeys.some(key => fragment.getAll(key).length > 1)
    || ["error", "error_code", "error_description", "code", "token", "token_hash",
      "provider_token", "provider_refresh_token"].some(key => fragment.has(key))
    || (fragment.has("expires_in") && !/^[1-9]\d{0,9}$/.test(fragment.get("expires_in") ?? ""))) {
    return { kind: "invalid" };
  }
  const parsed = credentialsSchema.safeParse(Object.fromEntries(fragment));
  return parsed.success ? { kind: "valid", credentials: parsed.data } : { kind: "invalid" };
}

export function passwordProblem(password: string, confirmation: string): string {
  if (!z.string().min(12).max(128).safeParse(password).success) {
    return "Use a password between 12 and 128 characters.";
  }
  return password === confirmation ? "" : "The passwords must match.";
}
