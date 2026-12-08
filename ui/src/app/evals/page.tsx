"use client";

import { useCallback, useEffect, useState } from "react";
import { Award, CheckCircle2, XCircle, Play, BarChart3, RefreshCw, ShieldAlert, History } from "lucide-react";
import { authedFetch } from "@/lib/daemon";

interface EvalSuite {
  id: "control-plane" | "repro-ast" | "isolation";
  name: string;
  description: string;
  tags: string[];
}

interface EvalRow {
  id: string;
  name: string;
  status: "PASS" | "FAIL";
  duration: string;
  detail: string;
}

interface EvalSummary {
  suite: string;
  total: number;
  passed: number;
  pass_rate: number;
  elapsed_seconds: number;
  results: EvalRow[];
}

const SUITES: EvalSuite[] = [
  {
    id: "control-plane",
    name: "Control Plane Blast Radius & Approval Gates",
    description:
      "Runs live impact classification against destructive shell, read-only, and code-edit actions to verify policy containment and approval gate precision.",
    tags: ["Impact Analysis", "Approval Gates", "Live Daemon"],
  },
  {
    id: "repro-ast",
    name: "Reproduction Gate & AST Patch Conformance",
    description:
      "Creates a failing reproduction testbed, applies a fuzzy ASTCodeEditor patch with Python syntax guards, and verifies resolution end-to-end.",
    tags: ["ReproductionEngine", "ASTCodeEditor", "Live Daemon"],
  },
  {
    id: "isolation",
    name: "Multi-Session Workspace Isolation",
    description:
      "Validates concurrent session file isolation with zero cross-session state leakage.",
    tags: ["Concurrency", "Isolation", "Live Daemon"],
  },
];

interface EvalHistoryItem {
  id: string;
  suite: string;
  total: number;
  passed: number;
  pass_rate: number;
  elapsed_seconds: number;
  created_at: string;
}

export default function EvalsPage() {
  const [selectedSuite, setSelectedSuite] = useState<EvalSuite["id"]>("control-plane");
  const [isRunning, setIsRunning] = useState(false);
  const [summary, setSummary] = useState<EvalSummary | null>(null);
  const [history, setHistory] = useState<EvalHistoryItem[]>([]);
  const [error, setError] = useState("");

  const loadHistory = useCallback(async () => {
    try {
      const resp = await authedFetch("/evals/history");
      if (resp.ok) {
        const data = await resp.json();
        setHistory(Array.isArray(data.runs) ? data.runs : []);
      }
    } catch {
      // optional cloud history
    }
  }, []);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const resp = await authedFetch("/evals/history");
        if (!active || !resp.ok) return;
        const data = await resp.json();
        if (active) setHistory(Array.isArray(data.runs) ? data.runs : []);
      } catch {
        // optional cloud history
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  const handleRunEval = async () => {
    setIsRunning(true);
    setError("");
    setSummary(null);

    try {
      const resp = await authedFetch("/evals/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ suite: selectedSuite }),
      });
      if (!resp.ok) {
        const body = await resp.json().catch(() => ({}));
        throw new Error(body.detail || `Evaluation failed (HTTP ${resp.status})`);
      }
      const data: EvalSummary = await resp.json();
      setSummary(data);
      loadHistory();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run evaluation against daemon");
    } finally {
      setIsRunning(false);
    }
  };

  return (
    <div className="max-w-6xl mx-auto px-4 sm:px-6 py-8 sm:py-10 w-full">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 mb-8">
        <div>
          <h1 className="text-2xl sm:text-3xl font-bold text-white mb-2 flex items-center gap-2">
            <Award className="w-7 h-7 text-blue-400" /> Benchmark Evaluation Center
          </h1>
          <p className="text-sm text-slate-400">
            Execute live conformance, AST patching, and control-plane safety suites directly against the TOWIU daemon.
          </p>
        </div>

        <button
          type="button"
          onClick={handleRunEval}
          disabled={isRunning}
          className="px-5 py-2.5 rounded-lg bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-500 hover:to-indigo-500 text-white text-sm font-semibold flex items-center gap-2 shadow-md disabled:opacity-50 transition-all cursor-pointer w-fit"
        >
          {isRunning ? <RefreshCw className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4 fill-current" />}
          {isRunning ? "Evaluating…" : "Run Selected Suite"}
        </button>
      </div>

      {error && (
        <div role="alert" className="mb-6 p-3.5 rounded-xl bg-rose-500/10 border border-rose-500/20 text-xs text-rose-300 flex items-center gap-2">
          <ShieldAlert className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-8">
        {/* Left: Suite Selection */}
        <div className="lg:col-span-5 space-y-3">
          <h2 className="text-base font-semibold text-white">Select Evaluation Suite</h2>
          {SUITES.map((suite) => {
            const active = selectedSuite === suite.id;
            return (
              <button
                key={suite.id}
                type="button"
                onClick={() => setSelectedSuite(suite.id)}
                aria-pressed={active}
                className={`w-full text-left p-5 rounded-xl border cursor-pointer transition-all ${
                  active
                    ? "bg-blue-600/10 border-blue-500 shadow-md"
                    : "bg-white/5 border-white/10 hover:border-white/20"
                }`}
              >
                <div className="flex items-center justify-between mb-2 gap-2">
                  <h3 className="text-sm font-bold text-white">{suite.name}</h3>
                </div>
                <p className="text-xs text-slate-400 leading-relaxed mb-3">{suite.description}</p>
                <div className="flex flex-wrap gap-1.5">
                  {suite.tags.map((tag) => (
                    <span
                      key={tag}
                      className="text-[10px] px-2 py-0.5 rounded bg-white/5 border border-white/10 text-slate-300"
                    >
                      {tag}
                    </span>
                  ))}
                </div>
              </button>
            );
          })}
        </div>

        {/* Right: Scoreboard & Results */}
        <div className="lg:col-span-7 flex flex-col gap-4">
          <div className="bg-white/5 border border-white/10 rounded-xl p-5 backdrop-blur-md">
            <h3 className="text-sm font-semibold text-white mb-4 flex items-center gap-2">
              <BarChart3 className="w-4 h-4 text-emerald-400" /> Live Telemetry &amp; Pass Rates
            </h3>

            <div className="grid grid-cols-3 gap-3 mb-6 text-center">
              <div className="p-3 rounded-lg bg-black/40 border border-white/5">
                <p className="text-2xl font-bold text-white">
                  {summary ? `${summary.passed} / ${summary.total}` : "—"}
                </p>
                <p className="text-[11px] text-slate-400">Checks Passed</p>
              </div>
              <div className="p-3 rounded-lg bg-black/40 border border-white/5">
                <p className={`text-2xl font-bold ${summary ? (summary.pass_rate === 100 ? "text-emerald-400" : "text-amber-400") : "text-slate-500"}`}>
                  {summary ? `${summary.pass_rate}%` : "—"}
                </p>
                <p className="text-[11px] text-slate-400">Pass Rate</p>
              </div>
              <div className="p-3 rounded-lg bg-black/40 border border-white/5">
                <p className="text-2xl font-bold text-blue-400">
                  {summary ? `${summary.elapsed_seconds}s` : "—"}
                </p>
                <p className="text-[11px] text-slate-400">Elapsed Time</p>
              </div>
            </div>

            <h4 className="text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">
              Verification Cases
            </h4>

            {!summary ? (
              <div className="p-8 border border-dashed border-white/10 rounded-lg text-center text-xs text-slate-500">
                Click &quot;Run Selected Suite&quot; to execute live conformance checks against the daemon.
              </div>
            ) : (
              <div className="space-y-2">
                {summary.results.map((res) => (
                  <div
                    key={res.id}
                    className="p-3 rounded-lg bg-black/50 border border-white/5 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs"
                  >
                    <div className="flex items-start gap-2.5 min-w-0">
                      {res.status === "PASS" ? (
                        <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
                      ) : (
                        <XCircle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
                      )}
                      <div className="min-w-0">
                        <div className="font-mono text-white font-semibold truncate">{res.name}</div>
                        <div className="text-[11px] text-slate-400">{res.detail}</div>
                      </div>
                    </div>

                    <div className="flex items-center gap-3 shrink-0">
                      <span className="text-slate-400 font-mono">{res.duration}</span>
                      <span
                        className={`px-2 py-0.5 rounded font-bold text-[10px] border ${
                          res.status === "PASS"
                            ? "bg-emerald-500/10 text-emerald-400 border-emerald-500/20"
                            : "bg-rose-500/10 text-rose-400 border-rose-500/20"
                        }`}
                      >
                        {res.status}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {history.length > 0 && (
            <div className="bg-white/5 border border-white/10 rounded-xl p-5 backdrop-blur-md">
              <h3 className="text-xs font-semibold text-slate-300 uppercase tracking-wider mb-3 flex items-center gap-2">
                <History className="w-3.5 h-3.5 text-blue-400" /> Pacy Labs Cloud Eval History (Supabase)
              </h3>
              <div className="space-y-1.5">
                {history.map((run) => (
                  <div
                    key={run.id}
                    className="p-2.5 rounded-lg bg-black/40 border border-white/5 flex items-center justify-between text-xs font-mono"
                  >
                    <span className="text-slate-200">{run.suite}</span>
                    <div className="flex items-center gap-3 text-[11px] text-slate-400">
                      <span>{run.passed}/{run.total} ({run.pass_rate}%)</span>
                      <span>{run.elapsed_seconds}s</span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
