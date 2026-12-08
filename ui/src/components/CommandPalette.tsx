"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Search, FileCode, Compass, Terminal, Brain, Award, Key, LogIn, X } from "lucide-react";
import { authedFetch } from "@/lib/daemon";

interface FileResult {
  name: string;
  path: string;
}

const ROUTES = [
  { href: "/", label: "Agent Console", hint: "Live stream, steering, browser, diff review", icon: Compass },
  { href: "/ide", label: "Workspace IDE & File Viewer", hint: "Code, images, Markdown, CSV, PDF, Git Diff", icon: FileCode },
  { href: "/terminal", label: "Workspace Terminal", hint: "Interactive daemon shell", icon: Terminal },
  { href: "/meta", label: "Harness² (Meta-Harness)", hint: "Propose · Probe · Compose in isolated worktrees", icon: Brain },
  { href: "/evals", label: "Benchmark Evaluation Center", hint: "Control-plane, AST repro, and isolation suites", icon: Award },
  { href: "/settings", label: "Model Endpoints & Policies", hint: "BYOK providers, discovery, capability policies", icon: Key },
  { href: "/login", label: "Sign In / Daemon Auth", hint: "Supabase Auth or shared token", icon: LogIn },
];

export function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const router = useRouter();
  const [query, setQuery] = useState("");
  const [files, setFiles] = useState<FileResult[]>([]);

  useEffect(() => {
    if (!open) return;
    let active = true;
    (async () => {
      try {
        const resp = await authedFetch(`/files/search?q=${encodeURIComponent(query)}`);
        if (active && resp.ok) {
          const data = await resp.json();
          setFiles((data.entries || []).slice(0, 8));
        }
      } catch {
        // daemon optional
      }
    })();
    return () => {
      active = false;
    };
  }, [open, query]);

  if (!open) return null;

  const q = query.trim().toLowerCase();
  const filteredRoutes = q
    ? ROUTES.filter((r) => r.label.toLowerCase().includes(q) || r.hint.toLowerCase().includes(q))
    : ROUTES;

  const go = (href: string) => {
    onClose();
    setQuery("");
    router.push(href);
  };

  return (
    <div
      className="fixed inset-0 z-[100] bg-black/65 backdrop-blur-sm flex items-start justify-center pt-20 px-4"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-label="Command palette"
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-xl rounded-2xl bg-[#090d1a] border border-white/15 shadow-2xl overflow-hidden animate-fade-in"
      >
        <div className="flex items-center gap-2.5 px-4 py-3 border-b border-white/10">
          <Search className="w-4 h-4 text-blue-400 shrink-0" />
          <input
            autoFocus
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") onClose();
              if (e.key === "Enter") {
                if (filteredRoutes.length > 0) go(filteredRoutes[0].href);
                else if (files.length > 0) go(`/ide?file=${encodeURIComponent(files[0].path)}`);
              }
            }}
            placeholder="Jump to page or workspace file… (Esc to close)"
            className="flex-1 bg-transparent text-sm text-white focus:outline-none"
          />
          <button type="button" onClick={onClose} className="text-slate-400 hover:text-white cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="max-h-96 overflow-y-auto p-2 space-y-3">
          {filteredRoutes.length > 0 && (
            <div>
              <p className="px-2.5 py-1 text-[10px] font-bold uppercase tracking-wider text-slate-500">
                Surfaces
              </p>
              <div className="space-y-0.5">
                {filteredRoutes.map((r) => {
                  const Icon = r.icon;
                  return (
                    <button
                      key={r.href}
                      type="button"
                      onClick={() => go(r.href)}
                      className="w-full text-left px-3 py-2 rounded-lg hover:bg-blue-600/20 flex items-center gap-3 transition-colors cursor-pointer"
                    >
                      <Icon className="w-4 h-4 text-blue-400 shrink-0" />
                      <div className="min-w-0">
                        <div className="text-xs font-semibold text-white">{r.label}</div>
                        <div className="text-[11px] text-slate-400 truncate">{r.hint}</div>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {files.length > 0 && (
            <div>
              <p className="px-2.5 py-1 text-[10px] font-bold uppercase tracking-wider text-slate-500">
                Workspace Files
              </p>
              <div className="space-y-0.5">
                {files.map((f) => (
                  <button
                    key={f.path}
                    type="button"
                    onClick={() => go(`/ide?file=${encodeURIComponent(f.path)}`)}
                    className="w-full text-left px-3 py-2 rounded-lg hover:bg-indigo-600/20 flex items-center gap-2.5 font-mono text-xs text-slate-200 transition-colors cursor-pointer"
                  >
                    <FileCode className="w-3.5 h-3.5 text-indigo-400 shrink-0" />
                    <span className="truncate">{f.path}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {filteredRoutes.length === 0 && files.length === 0 && (
            <p className="text-xs text-slate-500 text-center py-6">No matching pages or files.</p>
          )}
        </div>
      </div>
    </div>
  );
}
