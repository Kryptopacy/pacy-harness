"use client";

import "@xterm/xterm/css/xterm.css";
import { useCallback, useEffect, useRef, useState } from "react";
import { Terminal as TerminalIcon, Power, RefreshCw } from "lucide-react";
import { daemonWsUrl } from "@/lib/daemon";
import { getCredential } from "@/lib/auth";

type ConnState = "connecting" | "connected" | "disconnected";

export default function TerminalPage() {
  const termRef = useRef<HTMLDivElement>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const [connState, setConnState] = useState<ConnState>("connecting");
  const [connectSeq, setConnectSeq] = useState(0);

  const reconnect = useCallback(() => {
    wsRef.current?.close();
    setConnState("connecting");
    setConnectSeq((s) => s + 1);
  }, []);

  useEffect(() => {
    let disposed = false;
    let ws: WebSocket | null = null;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    let term: any = null;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    let fitAddon: any = null;
    let resizeObserver: ResizeObserver | null = null;

    const onResize = () => {
      try {
        fitAddon?.fit();
        if (ws && ws.readyState === WebSocket.OPEN && term) {
          ws.send(JSON.stringify({ type: "resize", cols: term.cols, rows: term.rows }));
        }
      } catch {
        // ignore fit errors during teardown
      }
    };

    (async () => {
      const [{ Terminal }, { FitAddon }] = await Promise.all([
        import("@xterm/xterm"),
        import("@xterm/addon-fit"),
      ]);
      if (disposed || !termRef.current) return;

      termRef.current.innerHTML = "";
      term = new Terminal({
        cursorBlink: true,
        fontSize: 13,
        fontFamily: "Menlo, Consolas, monospace",
        theme: {
          background: "#03060f",
          foreground: "#e2e8f0",
          cursor: "#38bdf8",
          selectionBackground: "#334155",
        },
      });
      fitAddon = new FitAddon();
      term.loadAddon(fitAddon);
      term.open(termRef.current);
      fitAddon.fit();

      window.addEventListener("resize", onResize);
      if (typeof ResizeObserver !== "undefined" && termRef.current) {
        resizeObserver = new ResizeObserver(onResize);
        resizeObserver.observe(termRef.current);
      }

      term.writeln("\x1b[36mTOWIU — workspace terminal\x1b[0m");
      term.writeln("\x1b[90mCommands run against the daemon workspace. Type away.\x1b[0m\r\n");

      const token = await getCredential();
      if (disposed) return;

      const sp = typeof window !== "undefined" ? new URLSearchParams(window.location.search) : null;
      const sessionParam = sp?.get("session");
      const queryParts: string[] = [];
      if (token) queryParts.push(`token=${encodeURIComponent(token)}`);
      if (sessionParam) queryParts.push(`session_id=${encodeURIComponent(sessionParam)}`);
      const queryString = queryParts.length ? `?${queryParts.join("&")}` : "";

      ws = new WebSocket(`${daemonWsUrl("/ws/terminal")}${queryString}`);
      wsRef.current = ws;

      ws.onopen = () => {
        if (!disposed) {
          setConnState("connected");
          onResize();
        }
      };
      ws.onerror = () => {
        if (!disposed) {
          setConnState("disconnected");
          term?.writeln("\r\n\x1b[31m[terminal connection error]\x1b[0m");
        }
      };
      ws.onclose = () => {
        if (!disposed) {
          setConnState("disconnected");
          term?.writeln("\r\n\x1b[31m[terminal session closed]\x1b[0m");
        }
      };
      ws.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          if (data.type === "output" && typeof data.data === "string") {
            term?.write(data.data.replace(/\n/g, "\r\n"));
          } else if (data.type === "exit") {
            term?.writeln(`\r\n\x1b[90m[shell exited with code ${data.code}]\x1b[0m`);
          }
        } catch {
          // ignore malformed frame
        }
      };

      term.onData((data: string) => {
        if (ws && ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "input", data }));
        }
      });
    })();

    return () => {
      disposed = true;
      window.removeEventListener("resize", onResize);
      resizeObserver?.disconnect();
      ws?.close();
      wsRef.current = null;
      term?.dispose();
    };
  }, [connectSeq]);

  return (
    <div className="flex-1 flex flex-col min-h-[calc(100dvh-116px)] p-4 sm:p-6 gap-4 max-w-7xl mx-auto w-full">
      <div className="flex items-center justify-between p-4 rounded-xl bg-white/5 border border-white/10 backdrop-blur-md">
        <div className="flex items-center gap-3">
          <div className="p-2 rounded-lg bg-emerald-500/10 border border-emerald-500/20 text-emerald-400">
            <TerminalIcon className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-sm font-bold text-white flex items-center gap-2">
              Workspace Terminal
              <span
                className={`w-2 h-2 rounded-full ${
                  connState === "connected"
                    ? "bg-emerald-400"
                    : connState === "connecting"
                    ? "bg-amber-400 animate-pulse"
                    : "bg-rose-400"
                }`}
              />
            </h2>
            <p className="text-xs text-slate-400">
              {connState === "connected"
                ? "Shell attached to the daemon workspace"
                : connState === "connecting"
                ? "Connecting to daemon shell…"
                : "Disconnected from daemon shell"}
            </p>
          </div>
        </div>
        {connState === "connected" ? (
          <button
            type="button"
            onClick={() => wsRef.current?.close()}
            className="text-xs px-3 py-1.5 rounded-lg border border-white/10 bg-white/5 text-slate-300 hover:text-white hover:bg-white/10 flex items-center gap-1.5 cursor-pointer transition-colors"
          >
            <Power className="w-3.5 h-3.5" /> Detach
          </button>
        ) : (
          <button
            type="button"
            onClick={reconnect}
            className="text-xs px-3 py-1.5 rounded-lg border border-emerald-500/30 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20 flex items-center gap-1.5 cursor-pointer transition-colors"
          >
            <RefreshCw className="w-3.5 h-3.5" /> Reconnect
          </button>
        )}
      </div>

      <div className="flex-1 rounded-xl bg-[#03060f]/90 border border-white/10 overflow-hidden p-2 min-h-[420px]">
        <div ref={termRef} className="w-full h-full" />
      </div>
    </div>
  );
}
