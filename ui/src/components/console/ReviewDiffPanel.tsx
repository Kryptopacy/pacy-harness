"use client";

import { useState } from "react";
import { Check, CheckCircle, ExternalLink, FileCode, GitBranch, GitPullRequest, RefreshCw, X } from "lucide-react";
import type { GitDiffData } from "./types";

function statusBadge(status: string) {
  switch (status.trim()) {
    case "M":
      return <span className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-amber-500/20 text-amber-300 border border-amber-500/30">M</span>;
    case "A":
    case "??":
      return <span className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">A</span>;
    case "D":
      return <span className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-rose-500/20 text-rose-300 border border-rose-500/30">D</span>;
    default:
      return <span className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-slate-500/20 text-slate-300 border border-slate-500/30">{status}</span>;
  }
}

function filterDiffForFile(rawDiff: string, selectedFile: string | null): string {
  if (!selectedFile || !rawDiff) return rawDiff;
  const sections = rawDiff.split(/(?=^diff --git )/m);
  const target = selectedFile.replace(/\\/g, "/");
  const matched = sections.filter(
    (s) => s.includes(`b/${target}`) || s.includes(`a/${target}`)
  );
  return matched.length > 0 ? matched.join("") : `No diff hunks found for ${selectedFile}.`;
}

function renderDiffContent(rawDiff: string) {
  return rawDiff.split("\n").map((line, idx) => {
    if (line.startsWith("diff --git") || line.startsWith("index ")) {
      return (
        <div key={idx} className="text-slate-400 font-bold bg-white/5 px-3 py-1 my-1 rounded border border-white/5">
          {line}
        </div>
      );
    }
    if (line.startsWith("---") || line.startsWith("+++") || line.startsWith("@@")) {
      return (
        <div key={idx} className="text-indigo-400 bg-indigo-950/30 px-3 py-0.5">
          {line}
        </div>
      );
    }
    if (line.startsWith("+")) {
      return (
        <div key={idx} className="text-emerald-300 bg-emerald-950/30 px-3 py-0.2 border-l-2 border-emerald-500">
          {line}
        </div>
      );
    }
    if (line.startsWith("-")) {
      return (
        <div key={idx} className="text-rose-300 bg-rose-950/30 px-3 py-0.2 border-l-2 border-rose-500">
          {line}
        </div>
      );
    }
    return (
      <div key={idx} className="text-slate-300 px-3 py-0.2">
        {line}
      </div>
    );
  });
}

interface ReviewDiffPanelProps {
  diffData: GitDiffData | null;
  isLoadingDiff: boolean;
  selectedFile: string | null;
  setSelectedFile: (file: string | null) => void;
  prModalOpen: boolean;
  setPrModalOpen: (open: boolean) => void;
  prTitle: string;
  setPrTitle: (title: string) => void;
  prBody: string;
  setPrBody: (body: string) => void;
  isCreatingPR: boolean;
  prResult: { status: string; url?: string; message?: string; title?: string; branch?: string } | null;
  onCreatePR: () => void;
  onDiscardFile: (path: string) => void;
}

export function ReviewDiffPanel({
  diffData,
  isLoadingDiff,
  selectedFile,
  setSelectedFile,
  prModalOpen,
  setPrModalOpen,
  prTitle,
  setPrTitle,
  prBody,
  setPrBody,
  isCreatingPR,
  prResult,
  onCreatePR,
  onDiscardFile,
}: ReviewDiffPanelProps) {
  const [confirmDiscardFile, setConfirmDiscardFile] = useState<string | null>(null);

  return (
    <div className="flex-1 flex flex-col min-h-0 p-4 overflow-y-auto">
      {isLoadingDiff ? (
        <div className="flex-1 flex flex-col items-center justify-center text-slate-400 gap-2">
          <RefreshCw className="w-6 h-6 animate-spin text-blue-400" />
          <p className="text-xs">Inspecting workspace git status and diff...</p>
        </div>
      ) : !diffData || (!diffData.diff && diffData.files.length === 0) ? (
        <div className="flex-1 flex flex-col items-center justify-center text-slate-500 gap-2">
          <Check className="w-8 h-8 text-emerald-400/60" />
          <p className="text-sm font-semibold text-slate-300">Workspace is clean</p>
          <p className="text-xs text-slate-500">No uncommitted file changes or branch diffs detected.</p>
        </div>
      ) : (
        <div className="flex-1 flex flex-col gap-4 min-h-0">
          <div className="flex flex-wrap items-center justify-between gap-3 p-3 rounded-lg bg-white/5 border border-white/10">
            <div className="flex items-center gap-2 text-xs">
              <span className="px-2.5 py-1 rounded bg-black/40 border border-white/10 text-slate-200 flex items-center gap-1.5 font-mono">
                <GitBranch className="w-3.5 h-3.5 text-blue-400" /> {diffData.branch}
              </span>
              <span className="text-slate-400">
                {diffData.total_files} file{diffData.total_files !== 1 ? "s" : ""} modified
              </span>
            </div>

            <button
              type="button"
              onClick={() => setPrModalOpen(!prModalOpen)}
              className="px-3 py-1.5 rounded-lg bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-500 hover:to-indigo-500 text-white text-xs font-semibold flex items-center gap-1.5 transition-all cursor-pointer"
            >
              <GitPullRequest className="w-3.5 h-3.5" />
              {prModalOpen ? "Close PR Dialog" : "Create Pull Request"}
            </button>
          </div>

          {prModalOpen && (
            <div className="p-4 rounded-lg bg-black/60 border border-indigo-500/30 flex flex-col gap-3">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-bold text-white flex items-center gap-2">
                  <GitPullRequest className="w-4 h-4 text-indigo-400" /> One-Click GitHub Pull Request
                </h4>
                <button type="button" onClick={() => setPrModalOpen(false)} className="text-slate-400 hover:text-white cursor-pointer">
                  <X className="w-4 h-4" />
                </button>
              </div>

              <div className="flex flex-col gap-2">
                <label className="text-[11px] text-slate-400">PR Title</label>
                <input
                  type="text"
                  value={prTitle}
                  onChange={(e) => setPrTitle(e.target.value)}
                  placeholder="e.g. TOWIU: Autonomous update"
                  className="px-3 py-1.5 rounded bg-white/5 border border-white/10 text-white text-xs focus:outline-none focus:border-indigo-500 font-mono"
                />

                <label className="text-[11px] text-slate-400">Summary &amp; Verification Notes</label>
                <textarea
                  rows={4}
                  value={prBody}
                  onChange={(e) => setPrBody(e.target.value)}
                  placeholder="Provide PR description..."
                  className="px-3 py-1.5 rounded bg-white/5 border border-white/10 text-white text-xs focus:outline-none focus:border-indigo-500 font-mono"
                />

                <div className="flex items-center justify-between mt-2">
                  <span className="text-[11px] text-slate-500">
                    Uses local GitHub CLI (`gh pr create`) or prepares branch draft.
                  </span>
                  <button
                    type="button"
                    onClick={onCreatePR}
                    disabled={isCreatingPR}
                    className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold flex items-center gap-2 transition-all cursor-pointer disabled:opacity-50"
                  >
                    {isCreatingPR ? (
                      <>
                        <RefreshCw className="w-3.5 h-3.5 animate-spin" /> Creating PR...
                      </>
                    ) : (
                      <>
                        <Check className="w-3.5 h-3.5" /> Submit Pull Request
                      </>
                    )}
                  </button>
                </div>

                {prResult && (
                  <div className={`mt-2 p-3 rounded-lg text-xs ${prResult.status === "created" ? "bg-emerald-950/60 border border-emerald-500/40 text-emerald-300" : "bg-amber-950/60 border border-amber-500/40 text-amber-300"}`}>
                    {prResult.status === "created" && prResult.url ? (
                      <div className="flex items-center gap-2">
                        <CheckCircle className="w-4 h-4 text-emerald-400 shrink-0" />
                        <span>PR Created:</span>
                        <a href={prResult.url} target="_blank" rel="noreferrer" className="underline font-bold flex items-center gap-1 text-white">
                          {prResult.url} <ExternalLink className="w-3 h-3" />
                        </a>
                      </div>
                    ) : (
                      <div>
                        <p className="font-semibold">{prResult.message || "PR Draft prepared."}</p>
                        <p className="text-[11px] opacity-80 mt-1">Branch: {prResult.branch || diffData.branch}</p>
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>
          )}

          <div className="flex-1 grid grid-cols-1 md:grid-cols-12 gap-3 min-h-[300px]">
            <div className="md:col-span-4 p-3 rounded-lg bg-black/40 border border-white/5 flex flex-col gap-2 overflow-y-auto">
              <div className="text-[11px] font-bold text-slate-400 uppercase tracking-wider mb-1">
                Touched Files ({diffData.files.length})
              </div>
              {diffData.files.map((f, i) => (
                <div
                  key={i}
                  className={`flex items-center justify-between p-2 rounded text-left transition-colors text-xs font-mono ${
                    selectedFile === f.path ? "bg-indigo-600/30 border border-indigo-500/50 text-white" : "hover:bg-white/5 text-slate-300"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => setSelectedFile(selectedFile === f.path ? null : f.path)}
                    className="truncate flex items-center gap-1.5 flex-1 text-left cursor-pointer"
                    title={f.path}
                  >
                    <FileCode className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                    <span className="truncate">{f.path}</span>
                  </button>
                  <div className="flex items-center gap-1.5 shrink-0 ml-2">
                    {statusBadge(f.status)}
                    {confirmDiscardFile === f.path ? (
                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          onClick={() => {
                            setConfirmDiscardFile(null);
                            onDiscardFile(f.path);
                          }}
                          className="px-1.5 py-0.5 rounded bg-rose-600 hover:bg-rose-500 text-white text-[10px] font-sans font-semibold cursor-pointer"
                        >
                          Discard
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmDiscardFile(null)}
                          className="px-1.5 py-0.5 rounded bg-white/10 hover:bg-white/20 text-slate-300 text-[10px] font-sans cursor-pointer"
                        >
                          Cancel
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        onClick={() => setConfirmDiscardFile(f.path)}
                        title="Discard changes to this file"
                        className="p-1 rounded hover:bg-rose-500/20 text-slate-500 hover:text-rose-400 cursor-pointer transition-colors"
                      >
                        <X className="w-3 h-3" />
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>

            <div className="md:col-span-8 p-3 rounded-lg bg-black/60 border border-white/5 flex flex-col overflow-y-auto max-h-[500px]">
              <div className="text-[11px] font-bold text-slate-400 uppercase tracking-wider mb-2 flex items-center justify-between">
                <span>Unified Workspace Diff</span>
                {selectedFile && (
                  <button
                    type="button"
                    onClick={() => setSelectedFile(null)}
                    className="text-indigo-400 hover:text-indigo-300 font-mono lowercase cursor-pointer"
                  >
                    filtering: {selectedFile} ×
                  </button>
                )}
              </div>
              <div className="font-mono text-xs whitespace-pre-wrap space-y-0.5">
                {renderDiffContent(filterDiffForFile(diffData.diff, selectedFile))}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
