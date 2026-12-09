import { createClient } from "@supabase/supabase-js";
import { z } from "zod";
import type { Config } from "./api/contracts";
import type { InvitationAuth } from "./invitationFlow";

export function createInvitationAuth(config: Config): InvitationAuth {
  if (config.auth_mode !== "supabase" || !config.supabase_url || !config.supabase_publishable_key) {
    return { validate: async () => null, updatePassword: async () => false, clear: async () => undefined };
  }
  let client: ReturnType<typeof createClient> | null = createClient(config.supabase_url, config.supabase_publishable_key, {
    auth: { persistSession: false, autoRefreshToken: false, detectSessionInUrl: false,
      storageKey: "casefile-password-setup" },
  });
  async function discard(active: ReturnType<typeof createClient>): Promise<void> {
    try {
      await active.auth.signOut({ scope: "local" });
    } finally {
      await active.auth.dispose();
    }
  }
  return {
    validate: async credentials => {
      const active = client;
      if (!active) return null;
      const result = await active.auth.setSession(credentials);
      if (client !== active) {
        await discard(active);
        return null;
      }
      if (result.error || !result.data.session) return null;
      const verified = await active.auth.getUser();
      if (client !== active) {
        await discard(active);
        return null;
      }
      if (verified.error || !verified.data.user) return null;
      const email = z.email().max(254).safeParse(verified.data.user.email);
      return email.success ? email.data : null;
    },
    updatePassword: async password => {
      const active = client;
      if (!active) return false;
      const result = await active.auth.updateUser({ password });
      if (client !== active) {
        await discard(active);
        return false;
      }
      return result.error === null && result.data.user !== null;
    },
    clear: async () => {
      const active = client;
      client = null;
      if (active) await discard(active);
    },
  };
}
