"use client";

import type { AgentEvent } from "./types";

export function impactStyle(level?: string) {
  switch (level) {
    case "critical":
      return { box: "bg-rose-500/10 border-rose-500/50", text: "text-rose-300" };
    case "high":
      return { box: "bg-orange-500/10 border-orange-500/40", text: "text-orange-300" };
    case "medium":
      return { box: "bg-amber-500/10 border-amber-500/30", text: "text-amber-300" };
    default:
      return { box: "bg-amber-500/10 border-amber-500/40", text: "text-amber-300" };
  }
}

export function ApprovalGate({
  pendingApproval,
  onRespond,
}: {
  pendingApproval: AgentEvent;
  onRespond: (approved: boolean) => void;
}) {
  return (
    <div className={`m-3 p-4 rounded-lg border ${impactStyle(pendingApproval.impact?.level).box}`}>
      <p className={`text-xs font-bold mb-1 ${impactStyle(pendingApproval.impact?.level).text}`}>
        {pendingApproval.reason === "high-impact action requires confirmation"
          ? "High-impact action — confirm the consequences before it runs"
          : "Command requires your approval"}
      </p>
      <p className="text-xs font-mono text-slate-200 mb-2 break-all">
        {pendingApproval.tool}({JSON.stringify(pendingApproval.arguments)})
      </p>
      {pendingApproval.impact && (
        <div className="mb-3">
          <div className="flex items-center gap-2 mb-1">
            <span className={`text-[10px] font-bold uppercase tracking-wide ${impactStyle(pendingApproval.impact.level).text}`}>
              impact: {pendingApproval.impact.level}
            </span>
            {pendingApproval.impact.categories.map((c) => (
              <span key={c} className="text-[10px] px-1.5 py-0.5 rounded bg-white/5 text-slate-400 font-mono">
                {c}
              </span>
            ))}
          </div>
          <ul className="space-y-0.5">
            {pendingApproval.impact.reasons.map((r, i) => (
              <li key={i} className="text-[11px] text-slate-400 flex gap-1.5">
                <span className="text-slate-600">•</span> {r}
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="flex gap-2">
        <button
          type="button"
          onClick={() => onRespond(true)}
          className="px-4 py-1.5 rounded-md bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold cursor-pointer"
        >
          Approve
        </button>
        <button
          type="button"
          onClick={() => onRespond(false)}
          className="px-4 py-1.5 rounded-md bg-rose-600 hover:bg-rose-500 text-white text-xs font-semibold cursor-pointer"
        >
          Deny
        </button>
      </div>
    </div>
  );
}
