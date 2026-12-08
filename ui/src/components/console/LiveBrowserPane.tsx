"use client";

import { Camera, Globe } from "lucide-react";
import type { BrowserState } from "./types";

interface LiveBrowserPaneProps {
  browserState: BrowserState | null;
  browserUrlInput: string;
  setBrowserUrlInput: (url: string) => void;
  browserMode: "playwright" | "iframe";
  setBrowserMode: (mode: "playwright" | "iframe") => void;
  browserBusy: boolean;
  browserError: string;
  onAction: (action: "navigate" | "screenshot" | "scroll") => void;
}

export function LiveBrowserPane({
  browserState,
  browserUrlInput,
  setBrowserUrlInput,
  browserMode,
  setBrowserMode,
  browserBusy,
  browserError,
  onAction,
}: LiveBrowserPaneProps) {
  return (
    <div className="flex-1 flex flex-col p-4 gap-3 overflow-y-auto">
      <div className="flex flex-wrap items-center gap-2">
        <input
          type="text"
          value={browserUrlInput}
          onChange={(e) => setBrowserUrlInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && browserMode === "playwright") {
              onAction("navigate");
            }
          }}
          placeholder="http://localhost:3000"
          className="flex-1 min-w-[200px] px-3 py-1.5 rounded-lg bg-black/60 border border-white/10 text-xs font-mono text-white focus:outline-none focus:border-cyan-500"
        />
        <div className="flex rounded-lg border border-white/10 bg-black/40 p-0.5 text-[11px]">
          <button
            type="button"
            onClick={() => setBrowserMode("playwright")}
            className={`px-2.5 py-1 rounded cursor-pointer ${
              browserMode === "playwright" ? "bg-cyan-600 text-white" : "text-slate-400"
            }`}
          >
            Playwright
          </button>
          <button
            type="button"
            onClick={() => setBrowserMode("iframe")}
            className={`px-2.5 py-1 rounded cursor-pointer ${
              browserMode === "iframe" ? "bg-indigo-600 text-white" : "text-slate-400"
            }`}
          >
            Live iframe
          </button>
        </div>
        {browserMode === "playwright" && (
          <>
            <button
              type="button"
              disabled={browserBusy}
              onClick={() => onAction("navigate")}
              className="px-3 py-1.5 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
            >
              {browserBusy ? "Loading…" : "Navigate"}
            </button>
            <button
              type="button"
              disabled={browserBusy}
              onClick={() => onAction("screenshot")}
              title="Capture fresh screenshot"
              className="px-2.5 py-1.5 rounded-lg bg-white/10 hover:bg-white/15 text-slate-200 text-xs flex items-center gap-1 cursor-pointer"
            >
              <Camera className="w-3.5 h-3.5" /> Snap
            </button>
          </>
        )}
      </div>

      {browserError && (
        <div role="alert" className="p-2.5 rounded-lg bg-rose-500/10 border border-rose-500/20 text-xs text-rose-300">
          {browserError}
        </div>
      )}

      {browserMode === "iframe" ? (
        <iframe
          src={browserUrlInput}
          title="Live App Preview"
          className="flex-1 min-h-[420px] w-full rounded-xl border border-white/10 bg-white"
        />
      ) : browserState?.screenshot_b64 ? (
        <div className="space-y-3">
          <div className="rounded-xl border border-white/10 overflow-hidden bg-black/50">
            <div className="px-3 py-1.5 bg-white/5 border-b border-white/10 flex items-center justify-between text-[11px] font-mono text-slate-300">
              <span className="truncate">{browserState.title || browserState.url}</span>
              <span className="text-slate-500 truncate ml-2">{browserState.url}</span>
            </div>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={browserState.screenshot_b64}
              alt={browserState.title || "Browser viewport"}
              className="w-full h-auto max-h-[440px] object-contain bg-black"
            />
          </div>
          {(browserState.console_logs.length > 0 || browserState.network_errors.length > 0) && (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-[11px] font-mono">
              <div className="p-2.5 rounded-lg bg-black/40 border border-white/10 max-h-36 overflow-y-auto">
                <div className="text-slate-400 font-bold mb-1">Console ({browserState.console_logs.length})</div>
                {browserState.console_logs.map((l, i) => (
                  <div key={i} className={l.level === "error" || l.level === "pageerror" ? "text-rose-400" : "text-slate-300"}>
                    [{l.level}] {l.text}
                  </div>
                ))}
              </div>
              <div className="p-2.5 rounded-lg bg-black/40 border border-white/10 max-h-36 overflow-y-auto">
                <div className="text-slate-400 font-bold mb-1">Network Errors ({browserState.network_errors.length})</div>
                {browserState.network_errors.map((n, i) => (
                  <div key={i} className="text-amber-300 truncate">
                    {n.status} {n.method} {n.url}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="flex-1 flex flex-col items-center justify-center text-slate-500 space-y-2 p-6 min-h-[360px]">
          <Globe className="w-10 h-10 opacity-40 text-cyan-400" />
          <p className="text-sm font-semibold text-slate-300">In-Harness Browser Viewport</p>
          <p className="text-xs text-slate-500 max-w-sm text-center">
            Enter a URL and click Navigate, or ask the agent to inspect a localhost dev server with browser tools.
          </p>
        </div>
      )}
    </div>
  );
}
