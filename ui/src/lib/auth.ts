// Credential resolution for daemon requests.
//
// Preference order:
//   1. A live Supabase session (fresh access_token; short-lived by design)
//   2. The stored Supabase JWT saved at login (towiu_auth_token)
//   3. Shared daemon token (pacy_secret_token) for token-mode daemons

import { supabase, isSupabaseConfigured } from "./supabase";

export async function getCredential(): Promise<string> {
  if (isSupabaseConfigured && supabase) {
    try {
      const { data } = await supabase.auth.getSession();
      if (data?.session?.access_token) return data.session.access_token;
    } catch {
      // fall through to stored credentials
    }
  }
  if (typeof window === "undefined") return "";
  return (
    localStorage.getItem("towiu_auth_token") ||
    localStorage.getItem("pacy_secret_token") ||
    ""
  );
}

export function storeSupabaseToken(accessToken: string) {
  if (typeof window === "undefined") return;
  localStorage.setItem("towiu_auth_token", accessToken);
}

export function storeSharedToken(token: string) {
  if (typeof window === "undefined") return;
  // Clear any older towiu_auth_token so the newly saved shared token is never shadowed.
  localStorage.removeItem("towiu_auth_token");
  if (token.trim()) {
    localStorage.setItem("pacy_secret_token", token.trim());
  } else {
    localStorage.removeItem("pacy_secret_token");
  }
}

export function clearCredentials() {
  if (typeof window === "undefined") return;
  localStorage.removeItem("towiu_auth_token");
  localStorage.removeItem("pacy_secret_token");
}

export async function signOut(): Promise<void> {
  if (isSupabaseConfigured && supabase) {
    try {
      await supabase.auth.signOut();
    } catch {
      // best effort
    }
  }
  clearCredentials();
}
