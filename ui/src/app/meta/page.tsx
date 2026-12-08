"use client";

import { useEffect, useRef, useState } from "react";
import { Brain, CheckCircle, XCircle, Loader2, Layers, Square } from "lucide-react";
import { authedFetch, daemonWsUrl } from "@/lib/daemon";
import { getCredential } from "@/lib/auth";

interface ProbeSignals {
  tool_calls: Record<string, number>;
  tool_errors: number;
  iterations: number;
  verification_passed: boolean | null;
  context_compactions: number;
  final_message: string;
}

interface Candidate {
  index: number;
  proposal: { name: string; rationale: string };
  signals: ProbeSignals;
  score: number;
}

interface MetaResult {
  run_id: string;
  winner: number;
  winner_name: string;
  candidates: Candidate[];
  contrasts: string[];
  memory_updated: boolean;
  isolated_probes: boolean;
}

export default function MetaPage() {
  const [task, setTask] = useState("");
  const [k, setK] = useState(3);
  const [sequentialRefine, setSequentialRefine] = useState(false);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<MetaResult | null>(null);
  const [error, setError] = useState("");
  const [stage, setStage] = useState<string>("");

  const wsRef = useRef<WebSocket | null>(null);
  const runningRef = useRef(false);
  const fallbackRef = useRef(false);

  useEffect(() => {
    return () => {
      wsRef.current?.close();
      wsRef.current = null;
    };
  }, []);

  const cancelRun = () => {
    runningRef.current = false;
    fallbackRef.current = false;
    wsRef.current?.close();
    wsRef.current = null;
    setRunning(false);
    setStage("cancelled");
  };

  const solve = async () => {
    if (!task.trim() || runningRef.current) return;
    runningRef.current = true;
    fallbackRef.current = false;
    setRunning(true);
    setError("");
    setResult(null);
    setStage("connecting…");

    const token = await getCredential();
    const ws = new WebSocket(`${daemonWsUrl("/ws/meta")}${token ? `?token=${encodeURIComponent(token)}` : ""}`);
    wsRef.current = ws;

    ws.onopen = () => {
      ws.send(JSON.stringify({ task, k, sequential_refine: sequentialRefine, refine_rounds: 2 }));
      setStage("propose");
    };

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.type === "meta_harness") {
          const round = data.round ? ` (round ${data.round}${data.of ? "/" + data.of : ""})` : "";
          setStage(`${data.stage}${round}`);
        } else if (data.type === "complete") {
          setResult(data.result);
          setStage("done");
          runningRef.current = false;
          setRunning(false);
          ws.close();
        } else if (data.type === "error") {
          setError(data.message || "Meta-harness run failed");
          runningRef.current = false;
          setRunning(false);
          ws.close();
        }
      } catch {
        // ignore malformed frame
      }
    };

    ws.onerror = () => {
      if (fallbackRef.current || !runningRef.current) return;
      fallbackRef.current = true;
      setStage("falling back to REST…");
      authedFetch("/meta-solve", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ task, k, sequential_refine: sequentialRefine, refine_rounds: 2 }),
      })
        .then(async (resp) => {
          if (!resp.ok) {
            const body = await resp.json().catch(() => ({}));
            throw new Error(body.detail || resp.statusText);
          }
          setError("");
          setResult(await resp.json());
          setStage("done");
        })
        .catch((e: unknown) => {
          setError(e instanceof Error ? e.message : "REST fallback failed");
        })
        .finally(() => {
          runningRef.current = false;
          fallbackRef.current = false;
          setRunning(false);
        });
    };

    ws.onclose = (ev) => {
      if (fallbackRef.current) return;
      if (runningRef.current) {
        runningRef.current = false;
        setRunning(false);
        if (ev.code === 1008) {
          setError("Unauthorized — sign in or configure your daemon access token.");
        }
      }
    };
  };

  return (
    <div className="flex-1 flex flex-col min-h-[calc(100dvh-116px)] p-4 sm:p-6 gap-6 max-w-7xl mx-auto w-full">
      <div className="p-4 sm:p-5 rounded-xl bg-white/5 border border-white/10 backdrop-blur-md">
        <div className="flex items-center gap-3 mb-3">
          <div className="p-2 rounded-lg bg-violet-500/10 border border-violet-500/20 text-violet-400">
            <Brain className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-sm font-bold text-white">Harness² — Propose · Probe · Compose</h2>
            <p className="text-xs text-slate-400">
              {k} candidate harnesses execute your task in isolated worktrees; the winner is selected on reproduction
              verification and behavioral contrasts.
            </p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <input
            type="text"
            value={task}
            placeholder="Describe the task (e.g. 'Fix the date-parsing bug and prove it with a repro script')..."
            onChange={(e) => setTask(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && solve()}
            disabled={running}
            className="flex-1 min-w-[240px] px-4 py-2.5 rounded-lg bg-black/60 border border-white/10 text-white text-sm focus:outline-none focus:border-violet-500 disabled:opacity-50"
          />
          <select
            value={k}
            aria-label="Candidate count"
            onChange={(e) => setK(Number(e.target.value))}
            disabled={running}
            className="px-3 py-2.5 rounded-lg bg-black/60 border border-white/10 text-white text-sm"
          >
            {[2, 3, 4].map((n) => (
              <option key={n} value={n}>
                {n} candidates
              </option>
            ))}
          </select>
          <label className="flex items-center gap-2 px-3 py-2.5 rounded-lg bg-black/60 border border-white/10 text-xs text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={sequentialRefine}
              onChange={(e) => setSequentialRefine(e.target.checked)}
              disabled={running}
              className="accent-violet-500"
            />
            Refine ×2
          </label>
          {running ? (
            <button
              type="button"
              onClick={cancelRun}
              className="px-4 py-2.5 rounded-lg bg-rose-600/20 border border-rose-500/40 hover:bg-rose-600/30 text-rose-300 text-sm font-semibold flex items-center gap-2 cursor-pointer transition-colors"
            >
              <Square className="w-3.5 h-3.5 fill-current" /> Cancel
            </button>
          ) : (
            <button
              type="button"
              onClick={solve}
              disabled={!task.trim()}
              className="px-5 py-2.5 rounded-lg bg-gradient-to-r from-violet-600 to-indigo-600 hover:from-violet-500 hover:to-indigo-500 text-white text-sm font-semibold flex items-center gap-2 disabled:opacity-50 cursor-pointer transition-all"
            >
              <Layers className="w-4 h-4" /> Solve
            </button>
          )}
        </div>
        {error && (
          <div role="alert" className="mt-3 p-2.5 rounded-lg bg-rose-500/10 border border-rose-500/20 text-xs text-rose-300">
            {error}
          </div>
        )}
        {running && stage && (
          <p className="mt-3 text-xs text-violet-300 font-mono flex items-center gap-2">
            <Loader2 className="w-3 h-3 animate-spin" /> stage: {stage}
          </p>
        )}
      </div>

      {!result && !running && (
        <div className="flex-1 flex items-center justify-center p-10 rounded-xl border border-dashed border-white/10 bg-white/[0.02] text-center">
          <div className="max-w-md space-y-2">
            <Brain className="w-8 h-8 text-violet-400/70 mx-auto" />
            <h3 className="text-sm font-semibold text-white">Ready for Parallel Harness Probing</h3>
            <p className="text-xs text-slate-400 leading-relaxed">
              Enter a task above to spawn {k} isolated GitSwarm probes, compare verification gates and tool error rates,
              and automatically promote the winning patch into your workspace.
            </p>
          </div>
        </div>
      )}

      {result && (
        <>
          <div className="p-4 rounded-xl bg-emerald-900/20 border border-emerald-500/30">
            <div className="flex flex-wrap items-center gap-2 text-emerald-300 text-sm font-semibold">
              <CheckCircle className="w-4 h-4" />
              Winner: candidate {result.winner} ({result.winner_name})
              {result.memory_updated && (
                <span className="text-xs font-normal text-emerald-400">
                  · lesson recorded to experiential memory
                </span>
              )}
              {!result.isolated_probes && (
                <span className="text-xs font-normal text-amber-400">
                  · shared-workspace mode (workspace too large to snapshot)
                </span>
              )}
            </div>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 min-h-0 flex-1">
            <div className="rounded-xl bg-[#03060f]/90 border border-white/10 p-4 overflow-y-auto">
              <h3 className="text-xs font-bold text-white mb-3 flex items-center gap-2">
                <Layers className="w-3.5 h-3.5 text-violet-400" /> Candidates
              </h3>
              <div className="space-y-3">
                {result.candidates.map((c) => (
                  <div
                    key={c.index}
                    className={`p-3 rounded-lg border ${
                      c.index === result.winner
                        ? "border-emerald-500/40 bg-emerald-500/5"
                        : "border-white/10 bg-white/5"
                    }`}
                  >
                    <div className="flex items-center justify-between mb-1.5">
                      <span className="text-xs font-bold text-slate-200">
                        #{c.index} {c.proposal.name}{" "}
                        {c.index === result.winner && <span className="text-emerald-400">· winner</span>}
                      </span>
                      <span className="text-xs font-mono text-slate-400">score {c.score.toFixed(1)}</span>
                    </div>
                    <p className="text-[11px] text-slate-400 mb-2">{c.proposal.rationale}</p>
                    {c.signals.final_message && (
                      <p className="text-[11px] text-slate-300 bg-black/40 border border-white/5 rounded p-2 mb-2 line-clamp-3">
                        {c.signals.final_message}
                      </p>
                    )}
                    <div className="flex flex-wrap gap-1.5 text-[10px] font-mono">
                      <span
                        className={`px-1.5 py-0.5 rounded flex items-center gap-1 ${
                          c.signals.verification_passed === true
                            ? "bg-emerald-500/10 text-emerald-400"
                            : c.signals.verification_passed === false
                            ? "bg-rose-500/10 text-rose-400"
                            : "bg-slate-500/10 text-slate-400"
                        }`}
                      >
                        {c.signals.verification_passed === true ? (
                          <CheckCircle className="w-3 h-3" />
                        ) : c.signals.verification_passed === false ? (
                          <XCircle className="w-3 h-3" />
                        ) : null}
                        verification{" "}
                        {c.signals.verification_passed === null
                          ? "n/a"
                          : c.signals.verification_passed
                          ? "passed"
                          : "failed"}
                      </span>
                      <span className="px-1.5 py-0.5 rounded bg-white/5 text-slate-400">
                        {c.signals.iterations} iters
                      </span>
                      <span className="px-1.5 py-0.5 rounded bg-white/5 text-slate-400">
                        {c.signals.tool_errors} tool errors
                      </span>
                      {Object.entries(c.signals.tool_calls).map(([tool, n]) => (
                        <span key={tool} className="px-1.5 py-0.5 rounded bg-blue-500/10 text-blue-300">
                          {tool}×{n}
                        </span>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>

            <div className="rounded-xl bg-[#03060f]/90 border border-white/10 p-4 overflow-y-auto">
              <h3 className="text-xs font-bold text-white mb-3">Behavioral Contrasts</h3>
              <ul className="space-y-2">
                {result.contrasts.map((c, i) => (
                  <li key={i} className="text-xs text-slate-300 p-2.5 rounded-lg bg-white/5 border border-white/5">
                    {c}
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
