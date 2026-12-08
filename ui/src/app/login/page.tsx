"use client";

import Link from "next/link";
import { useEffect, useState, FormEvent } from "react";
import { useRouter } from "next/navigation";
import { KeyRound, Loader2, ShieldCheck, ArrowRight, Eye, EyeOff } from "lucide-react";
import { supabase, isSupabaseConfigured } from "@/lib/supabase";
import { storeSupabaseToken, storeSharedToken } from "@/lib/auth";
import { daemonHttpUrl } from "@/lib/daemon";

type AuthMode = "loading" | "supabase" | "token" | "none";
type SupabaseTab = "signin" | "signup";

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<AuthMode>("loading");
  const [tab, setTab] = useState<SupabaseTab>("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [sharedToken, setSharedToken] = useState("");
  const [notice, setNotice] = useState("");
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
      if (typeof window !== "undefined") {
        const searchParams = new URLSearchParams(window.location.search);
        const hashParams = new URLSearchParams(window.location.hash.replace(/^#/, ""));
        const cbErr =
          searchParams.get("error_description") ||
          searchParams.get("error") ||
          hashParams.get("error_description") ||
          hashParams.get("error");
        if (cbErr) {
          setError(decodeURIComponent(cbErr.replace(/\+/g, " ")));
          window.history.replaceState(null, "", window.location.pathname);
        }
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

  useEffect(() => {
    if (!supabase) return;
    supabase.auth.getSession().then(({ data }) => {
      if (data?.session?.access_token) {
        storeSupabaseToken(data.session.access_token);
        router.push("/");
      }
    });
    const { data } = supabase.auth.onAuthStateChange((event, session) => {
      if (event === "SIGNED_IN" && session?.access_token) {
        storeSupabaseToken(session.access_token);
        router.push("/");
      }
    });
    return () => data.subscription.unsubscribe();
  }, [router]);

  const signInWithGoogle = async () => {
    if (!supabase) return;
    setBusy(true);
    setError("");
    setNotice("");
    const { error } = await supabase.auth.signInWithOAuth({
      provider: "google",
      options: { redirectTo: window.location.origin + "/login" },
    });
    if (error) {
      setError(error.message);
      setBusy(false);
    }
  };

  const handlePasswordSubmit = async (e?: FormEvent) => {
    e?.preventDefault();
    if (!supabase || !email.trim() || !password) return;
    setBusy(true);
    setError("");
    setNotice("");

    if (tab === "signup") {
      const { data, error } = await supabase.auth.signUp({
        email: email.trim(),
        password,
        options: { emailRedirectTo: window.location.origin + "/login" },
      });
      setBusy(false);
      if (error) {
        setError(error.message);
        return;
      }
      if (data?.session?.access_token) {
        storeSupabaseToken(data.session.access_token);
        router.push("/");
        return;
      }
      setNotice(`Verification link sent to ${email.trim()}. Confirm your email, then sign in.`);
      setTab("signin");
      return;
    }

    const { error } = await supabase.auth.signInWithPassword({ email: email.trim(), password });
    setBusy(false);
    if (error) {
      setError(error.message);
      return;
    }
    await finish();
  };

  const sendMagicLink = async () => {
    if (!supabase || !email.trim()) return;
    setBusy(true);
    setError("");
    setNotice("");
    const { error } = await supabase.auth.signInWithOtp({
      email: email.trim(),
      options: { emailRedirectTo: window.location.origin + "/login" },
    });
    setBusy(false);
    if (error) {
      setError(error.message);
      return;
    }
    setNotice(`Magic sign-in link sent to ${email.trim()}. Open it on this device to finish.`);
  };

  const sendPasswordReset = async () => {
    if (!supabase || !email.trim()) {
      setError("Enter your email address above first so we can send a reset link.");
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    const { error } = await supabase.auth.resetPasswordForEmail(email.trim(), {
      redirectTo: window.location.origin + "/settings",
    });
    setBusy(false);
    if (error) {
      setError(error.message);
      return;
    }
    setNotice(`Password reset instructions sent to ${email.trim()}.`);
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
      setError("Could not reach daemon to verify token. Confirm the daemon is running.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex-1 flex items-center justify-center p-6">
      <div className="w-full max-w-md bg-white/5 border border-white/10 rounded-2xl p-8 backdrop-blur-xl shadow-2xl">
        <div className="flex items-center gap-3 mb-6">
          <div className="p-2.5 rounded-xl bg-blue-500/10 border border-blue-500/20 text-blue-400">
            <ShieldCheck className="w-6 h-6" />
          </div>
          <div>
            <h1 className="text-lg font-bold text-white">
              {tab === "signup" && mode === "supabase" ? "Create a Pacy Labs Account" : "Sign in to TOWIU"}
            </h1>
            <p className="text-xs text-slate-400">Shared Pacy Labs Auth across Console, IDE, and Terminal.</p>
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
              className="w-full py-2.5 px-4 rounded-lg bg-white text-slate-900 hover:bg-slate-100 text-sm font-semibold flex items-center justify-center gap-2.5 disabled:opacity-50 cursor-pointer transition-colors"
            >
              <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
                <path fill="#4285F4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" />
                <path fill="#34A853" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" />
                <path fill="#FBBC05" d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.06H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.94l2.85-2.22.81-.63z" />
                <path fill="#EA4335" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.06l3.66 2.84c.87-2.6 3.3-4.52 6.16-4.52z" />
              </svg>
              Continue with Google
            </button>

            <div className="flex items-center gap-3 text-[10px] text-slate-500 uppercase tracking-wider">
              <div className="h-px flex-1 bg-white/10" /> or with email <div className="h-px flex-1 bg-white/10" />
            </div>

            <div role="tablist" aria-label="Authentication mode" className="grid grid-cols-2 gap-1 p-1 rounded-lg bg-black/40 border border-white/10 text-xs">
              <button
                type="button"
                role="tab"
                aria-selected={tab === "signin"}
                onClick={() => { setTab("signin"); setError(""); setNotice(""); }}
                className={`py-1.5 rounded-md font-semibold cursor-pointer transition-colors ${
                  tab === "signin" ? "bg-blue-600 text-white" : "text-slate-400 hover:text-white"
                }`}
              >
                Sign In
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={tab === "signup"}
                onClick={() => { setTab("signup"); setError(""); setNotice(""); }}
                className={`py-1.5 rounded-md font-semibold cursor-pointer transition-colors ${
                  tab === "signup" ? "bg-blue-600 text-white" : "text-slate-400 hover:text-white"
                }`}
              >
                Create Account
              </button>
            </div>

            <form onSubmit={handlePasswordSubmit} className="space-y-3">
              <div>
                <label htmlFor="login-email" className="block text-xs font-medium text-slate-300 mb-1">
                  Email
                </label>
                <input
                  id="login-email"
                  type="email"
                  required
                  value={email}
                  placeholder="you@pacylabs.xyz"
                  onChange={(e) => setEmail(e.target.value)}
                  className="w-full px-3.5 py-2.5 rounded-lg bg-black/50 border border-white/10 text-white text-sm focus:outline-none focus:border-blue-500"
                />
              </div>
              <div>
                <div className="flex items-center justify-between mb-1">
                  <label htmlFor="login-password" className="block text-xs font-medium text-slate-300">
                    Password {tab === "signin" && <span className="text-slate-500 font-normal">(optional for Magic Link)</span>}
                  </label>
                  {tab === "signin" && (
                    <button
                      type="button"
                      onClick={sendPasswordReset}
                      className="text-[11px] text-blue-400 hover:text-blue-300 cursor-pointer"
                    >
                      Forgot password?
                    </button>
                  )}
                </div>
                <div className="relative">
                  <input
                    id="login-password"
                    type={showPassword ? "text" : "password"}
                    required={tab === "signup"}
                    minLength={tab === "signup" ? 8 : undefined}
                    value={password}
                    placeholder={tab === "signup" ? "At least 8 characters" : "••••••••••••"}
                    onChange={(e) => setPassword(e.target.value)}
                    className="w-full pl-3.5 pr-10 py-2.5 rounded-lg bg-black/50 border border-white/10 text-white text-sm focus:outline-none focus:border-blue-500"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((v) => !v)}
                    aria-label={showPassword ? "Hide password" : "Show password"}
                    className="absolute right-2.5 top-2.5 p-1 text-slate-400 hover:text-white cursor-pointer"
                  >
                    {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                  </button>
                </div>
              </div>
              <div className="flex gap-2 pt-1">
                <button
                  type="submit"
                  disabled={busy || !email.trim() || !password}
                  className="flex-1 py-2.5 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-sm font-semibold disabled:opacity-50 cursor-pointer transition-colors"
                >
                  {busy
                    ? tab === "signup" ? "Creating account…" : "Signing in…"
                    : tab === "signup" ? "Sign Up" : "Sign In"}
                </button>
                {tab === "signin" && (
                  <button
                    type="button"
                    onClick={sendMagicLink}
                    disabled={busy || !email.trim()}
                    className="flex-1 py-2.5 rounded-lg bg-white/10 hover:bg-white/15 text-white text-sm font-semibold disabled:opacity-50 cursor-pointer transition-colors"
                  >
                    Magic Link
                  </button>
                )}
              </div>
            </form>

            {notice && (
              <div role="status" className="p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/25 text-xs text-emerald-300">
                {notice}
              </div>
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
