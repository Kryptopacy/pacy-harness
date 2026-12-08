"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Menu, X, LogOut, LogIn, Search } from "lucide-react";
import { daemonHttpUrl } from "@/lib/daemon";
import { getCredential, signOut } from "@/lib/auth";
import { CommandPalette } from "./CommandPalette";

const NAV_ITEMS = [
  { href: "/", label: "Agent Console" },
  { href: "/ide", label: "IDE" },
  { href: "/terminal", label: "Terminal" },
  { href: "/meta", label: "Harness²" },
  { href: "/evals", label: "Benchmarks" },
  { href: "/settings", label: "Model Endpoints" },
];

export function TopNav() {
  const pathname = usePathname();
  const router = useRouter();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [daemonVersion, setDaemonVersion] = useState<string>("v1.2.0");
  const [daemonOnline, setDaemonOnline] = useState<boolean | null>(null);
  const [hasCred, setHasCred] = useState(false);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    let active = true;
    const check = async () => {
      try {
        const cred = await getCredential();
        if (active) setHasCred(Boolean(cred));
      } catch {
        // ignore
      }
      try {
        const res = await fetch(`${daemonHttpUrl()}/health`);
        if (!active) return;
        if (res.ok) {
          const data = await res.json();
          setDaemonOnline(true);
          if (data?.version) setDaemonVersion(`v${data.version}`);
        } else {
          setDaemonOnline(false);
        }
      } catch {
        if (active) setDaemonOnline(false);
      }
    };
    check();
    const timer = setInterval(check, 30000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [pathname]);

  const handleSignOut = async () => {
    await signOut();
    setHasCred(false);
    setMobileOpen(false);
    router.push("/login");
  };

  const isActive = (href: string) =>
    href === "/" ? pathname === "/" : pathname?.startsWith(href);

  return (
    <header className="sticky top-0 z-50 border-b border-white/10 bg-[#050814]/85 backdrop-blur-md">
      <div className="px-4 sm:px-6 py-3 flex items-center justify-between gap-4">
        <div className="flex items-center gap-3 shrink-0">
          <Link href="/" className="flex items-center gap-2 group">
            <div className="w-8 h-8 rounded-lg bg-gradient-to-tr from-blue-600 via-indigo-600 to-violet-500 flex items-center justify-center font-bold text-white shadow-md shadow-blue-500/20 group-hover:scale-105 transition-transform">
              P
            </div>
            <span className="font-bold text-lg tracking-tight bg-gradient-to-r from-white via-slate-200 to-slate-400 bg-clip-text text-transparent">
              TOWIU
            </span>
          </Link>
          <span
            className="hidden sm:inline-flex items-center gap-1.5 text-[11px] px-2 py-0.5 rounded-full bg-blue-500/10 border border-blue-500/20 text-blue-300 font-mono"
            title={
              daemonOnline === true
                ? "Daemon reachable"
                : daemonOnline === false
                ? "Daemon unreachable"
                : "Checking daemon..."
            }
          >
            <span
              className={`w-1.5 h-1.5 rounded-full ${
                daemonOnline === true
                  ? "bg-emerald-400"
                  : daemonOnline === false
                  ? "bg-red-400"
                  : "bg-amber-400 animate-pulse"
              }`}
            />
            {daemonVersion}
          </span>
        </div>

        {/* Desktop Nav */}
        <nav aria-label="Main navigation" className="hidden lg:flex items-center gap-1 text-sm">
          {NAV_ITEMS.map((item) => {
            const active = isActive(item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                aria-current={active ? "page" : undefined}
                className={`px-3 py-1.5 rounded-md transition-colors ${
                  active
                    ? "bg-white/10 text-white font-medium"
                    : "text-slate-300 hover:text-white hover:bg-white/5"
                }`}
              >
                {item.label}
              </Link>
            );
          })}
        </nav>

        <div className="hidden lg:flex items-center gap-2.5 shrink-0">
          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            className="inline-flex items-center gap-1.5 text-xs px-2.5 py-1.5 rounded-md border border-white/10 bg-black/40 text-slate-400 hover:text-white hover:border-white/20 transition-colors cursor-pointer"
            title="Open Command Palette (Ctrl+K / Cmd+K)"
          >
            <Search className="w-3.5 h-3.5" />
            <kbd className="text-[10px] font-mono text-slate-300">Ctrl+K</kbd>
          </button>
          {hasCred ? (
            <button
              type="button"
              onClick={handleSignOut}
              className="inline-flex items-center gap-1.5 text-xs px-2.5 py-1.5 rounded-md border border-white/10 bg-white/5 text-slate-300 hover:text-white hover:bg-white/10 transition-colors cursor-pointer"
            >
              <LogOut className="w-3.5 h-3.5" />
              Sign Out
            </button>
          ) : (
            <Link
              href="/login"
              className={`inline-flex items-center gap-1.5 text-xs px-2.5 py-1.5 rounded-md border transition-colors ${
                isActive("/login")
                  ? "border-blue-500/40 bg-blue-500/15 text-blue-300"
                  : "border-white/10 bg-white/5 text-slate-300 hover:text-white hover:bg-white/10"
              }`}
            >
              <LogIn className="w-3.5 h-3.5" />
              Sign In
            </Link>
          )}
          <Link
            href="/build-with-us"
            className="text-xs font-semibold px-3 py-1.5 rounded-md bg-gradient-to-r from-blue-600 to-violet-600 text-white hover:opacity-90 shadow-sm transition-all"
          >
            Build With Us
          </Link>
        </div>

        {/* Mobile menu button */}
        <button
          type="button"
          aria-label="Toggle navigation menu"
          aria-expanded={mobileOpen}
          onClick={() => setMobileOpen((v) => !v)}
          className="lg:hidden p-2 rounded-md border border-white/10 bg-white/5 text-slate-300 hover:text-white"
        >
          {mobileOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
        </button>
      </div>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="lg:hidden border-t border-white/10 bg-[#050814] px-4 py-3 flex flex-col gap-1 animate-fade-in">
          {NAV_ITEMS.map((item) => {
            const active = isActive(item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => setMobileOpen(false)}
                aria-current={active ? "page" : undefined}
                className={`px-3 py-2 rounded-md text-sm transition-colors ${
                  active
                    ? "bg-blue-500/15 text-blue-300 font-medium"
                    : "text-slate-300 hover:text-white hover:bg-white/5"
                }`}
              >
                {item.label}
              </Link>
            );
          })}
          <div className="pt-2 mt-2 border-t border-white/10 flex items-center gap-2">
            {hasCred ? (
              <button
                type="button"
                onClick={handleSignOut}
                className="flex-1 inline-flex items-center justify-center gap-1.5 text-xs px-3 py-2 rounded-md border border-white/10 bg-white/5 text-slate-200"
              >
                <LogOut className="w-3.5 h-3.5" />
                Sign Out
              </button>
            ) : (
              <Link
                href="/login"
                onClick={() => setMobileOpen(false)}
                className="flex-1 inline-flex items-center justify-center gap-1.5 text-xs px-3 py-2 rounded-md border border-white/10 bg-white/5 text-slate-200"
              >
                <LogIn className="w-3.5 h-3.5" />
                Sign In
              </Link>
            )}
            <Link
              href="/build-with-us"
              onClick={() => setMobileOpen(false)}
              className="flex-1 text-center text-xs font-semibold px-3 py-2 rounded-md bg-gradient-to-r from-blue-600 to-violet-600 text-white"
            >
              Build With Us
            </Link>
          </div>
        </div>
      )}
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
    </header>
  );
}
