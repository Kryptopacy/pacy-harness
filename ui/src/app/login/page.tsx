"use client";

import Link from "next/link";
import { useEffect, useState, FormEvent } from "react";
import { useRouter } from "next/navigation";
import { KeyRound, Mail, Loader2, ShieldCheck, ArrowRight } from "lucide-react";
import { supabase, isSupabaseConfigured } from "@/lib/supabase";
import { storeSupabaseToken, storeSharedToken } from "@/lib/auth";
import { daemonHttpUrl } from "@/lib/daemon";

type AuthMode = "loading" | "supabase" | "token" | "none";

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<AuthMode>("loading");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [sharedToken, setSharedToken] = useState("");
  const [magicSent, setMagicSent] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    (async () => {
      try {
        const resp = await fetch(`${daemonHttpUrl()}/auth/mode`);
        const data = await resp.json();
        setMode(data.mode === "supabase" && !isSupabaseConfigured ? "token" : data.mode);
      } catch {
        setMode(isSupabaseConfigured ? "supabase" : "token");
      }
    })();
  }, []);

  const finish = async () => {
    if (isSupabaseConfigured && supabase) {
      const { data } = await supabase.auth.getSession();
      if (data?.session?.access_token) {
        storeSupabaseToken(data.session.access_token);
      }
    }
    router.push("/");
  };

  const signInWithGoogle = async () => {
    if (!supabase) return;
    setBusy(true);
    setError("");
    const { error } = await supabase.auth.signInWithOAuth({
      provider: "google",
      options: { redirectTo: window.location.origin + "/login" },
    });
    if (error) setError(error.message);
    setBusy(false);
  };

  const signInWithPassword = async (e?: FormEvent) => {
    e?.preventDefault();
    if (!supabase || !email || !password) return;
    setBusy(true);
    setError("");
    const { error } = await supabase.auth.signInWithPassword({ email, password });
    setBusy(false);
    if (error) {
      setError(error.message);
      return;
    }
    await finish();
  };

  const sendMagicLink = async () => {
    if (!supabase || !email) return;
    setBusy(true);
    setError("");
    const { error } = await supabase.auth.signInWithOtp({
      email,
      options: { emailRedirectTo: window.location.origin + "/login" },
    });
    setBusy(false);
    if (error) {
      setError(error.message);
      return;
    }
    setMagicSent(true);
  };

  const saveSharedToken = async (e?: FormEvent) => {
    e?.preventDefault();
    const candidate = sharedToken.trim();
    if (!candidate) return;
    setBusy(true);
    setError("");
    try {
      const resp = await fetch(`${daemonHttpUrl()}/auth/verify`, {
        headers: {
          Authorization: `Bearer ${candidate}`,
          "X-Pacy-Token": candidate,
        },
      });
      if (!resp.ok) {
        const body = await resp.json().catch(() => ({}));
        setError(body.detail || `Token rejected (HTTP ${resp.status})`);
        setBusy(false);
        return;
      }
      storeSharedToken(candidate);
      router.push("/");
    } catch {
      // Daemon unreachable: store token anyway with a warning or report error
      setError("Could not reach daemon to verify token. Confirm the daemon is running.");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (!supabase) return;
    const { data } = supabase.auth.onAuthStateChange((event) => {
      if (event === "SIGNED_IN") finish();
    });
    return () => data.subscription.unsubscribe();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div className="flex-1 flex items-center justify-center p-6">
      <div className="w-full max-w-md bg-white/5 border border-white/10 rounded-2xl p-8 backdrop-blur-xl shadow-2xl">
        <div className="flex items-center gap-3 mb-6">
          <div className="p-2.5 rounded-xl bg-blue-500/10 border border-blue-500/20 text-blue-400">
            <ShieldCheck className="w-6 h-6" />
          </div>
          <div>
            <h1 className="text-lg font-bold text-white">Sign in to TOWIU</h1>
            <p className="text-xs text-slate-400">Authenticate with the daemon&apos;s configured identity provider.</p>
          </div>
        </div>

        {mode === "loading" && (
          <div className="flex items-center justify-center py-10 text-slate-400">
            <Loader2 className="w-5 h-5 animate-spin" />
          </div>
        )}

        {mode === "supabase" && (
          <div className="space-y-4">
            <button
              type="button"
              onClick={signInWithGoogle}
              disabled={busy}
              className="w-full py-2.5 rounded-lg bg-white/10 hover:bg-white/15 text-white text-sm font-semibold flex items-center justify-center gap-2 disabled:opacity-50 cursor-pointer transition-colors"
            >
              <Mail className="w-4 h-4" /> Continue with Google
            </button>

            <div className="flex items-center gap-3 text-[10px] text-slate-500">
              <div className="h-px flex-1 bg-white/10" /> or <div className="h-px flex-1 bg-white/10" />
            </div>

            <form onSubmit={signInWithPassword} className="space-y-3">
              <div>
                <label htmlFor="login-email" className="block text-xs font-medium text-slate-300 mb-1">
                  Email
                </label>
                <input
                  id="login-email"
                  type="email"
                  required
                  value={email}
                  placeholder="you@company.com"
                  onChange={(e) => setEmail(e.target.value)}
                  className="w-full px-3.5 py-2.5 rounded-lg bg-black/50 border border-white/10 text-white text-sm focus:outline-none focus:border-blue-500"
                />
              </div>
              <div>
                <label htmlFor="login-password" className="block text-xs font-medium text-slate-300 mb-1">
                  Password <span className="text-slate-500 font-normal">(optional for Magic Link)</span>
                </label>
                <input
                  id="login-password"
                  type="password"
                  value={password}
                  placeholder="••••••••••••"
                  onChange={(e) => setPassword(e.target.value)}
                  className="w-full px-3.5 py-2.5 rounded-lg bg-black/50 border border-white/10 text-white text-sm focus:outline-none focus:border-blue-500"
                />
              </div>
              <div className="flex gap-2 pt-1">
                <button
                  type="submit"
                  disabled={busy || !email || !password}
                  className="flex-1 py-2.5 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-sm font-semibold disabled:opacity-50 cursor-pointer transition-colors"
                >
                  {busy ? "Signing in…" : "Sign In"}
                </button>
                <button
                  type="button"
                  onClick={sendMagicLink}
                  disabled={busy || !email}
                  className="flex-1 py-2.5 rounded-lg bg-white/10 hover:bg-white/15 text-white text-sm font-semibold disabled:opacity-50 cursor-pointer transition-colors"
                >
                  {magicSent ? "Magic link sent ✓" : "Magic Link"}
                </button>
              </div>
            </form>

            {magicSent && (
              <p className="text-xs text-emerald-400">
                Check your inbox — open the link on this device to finish signing in.
              </p>
            )}
          </div>
        )}

        {mode === "none" && (
          <div className="space-y-4">
            <p className="text-sm text-slate-300 leading-relaxed">
              The daemon is running in local-dev mode (no authentication required). You can head straight
              to the operator console.
            </p>
            <Link
              href="/"
              className="w-full py-2.5 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-sm font-semibold flex items-center justify-center gap-2 transition-colors"
            >
              Open Agent Console <ArrowRight className="w-4 h-4" />
            </Link>
          </div>
        )}

        {mode === "token" && (
          <form onSubmit={saveSharedToken} className="space-y-4">
            <div>
              <label htmlFor="daemon-token" className="block text-xs font-semibold text-slate-300 mb-1.5">
                Daemon Access Token
              </label>
              <input
                id="daemon-token"
                type="password"
                required
                value={sharedToken}
                placeholder="PACY_SECRET_TOKEN"
                onChange={(e) => setSharedToken(e.target.value)}
                className="w-full px-3.5 py-2.5 rounded-lg bg-black/50 border border-white/10 text-white text-sm font-mono focus:outline-none focus:border-blue-500"
              />
            </div>
            <button
              type="submit"
              disabled={busy || !sharedToken.trim()}
              className="w-full py-2.5 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-sm font-semibold flex items-center justify-center gap-2 disabled:opacity-50 cursor-pointer transition-colors"
            >
              {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <KeyRound className="w-4 h-4" />}
              {busy ? "Verifying…" : "Verify & Connect"}
            </button>
          </form>
        )}

        {error && (
          <div role="alert" className="mt-4 p-3 rounded-lg bg-rose-500/10 border border-rose-500/20 text-xs text-rose-300">
            {error}
          </div>
        )}
      </div>
    </div>
  );
}
