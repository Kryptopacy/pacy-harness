"use client";

import { MessageSquarePlus, Quote, X } from "lucide-react";
import type { OutputAnnotation } from "./types";

export function formatPromptWithRefs(promptText: string, refs: OutputAnnotation[]): string {
  const cleanPrompt = promptText.trim();
  if (refs.length === 0) return cleanPrompt;
  const refLines = refs.map((r, idx) => {
    const label = r.targetKind === "tool_call_end" ? "Tool Result" : "Agent Output";
    const lines = [`${idx + 1}. [${label} #${r.targetIndex + 1}]`];
    if (r.excerpt.trim()) lines.push(`   Quote: "${r.excerpt.trim()}"`);
    if (r.note.trim()) lines.push(`   Note: ${r.note.trim()}`);
    return lines.join("\n");
  });
  return `[REFERENCED OUTPUTS]\n${refLines.join("\n")}\n\n[OPERATOR REQUEST]\n${cleanPrompt || "Address the referenced annotations above."}`;
}

export function AnnotationComposer({
  excerpt,
  note,
  onChangeExcerpt,
  onChangeNote,
  onPinAndReference,
  onPinOnly,
  onCancel,
}: {
  excerpt: string;
  note: string;
  onChangeExcerpt: (val: string) => void;
  onChangeNote: (val: string) => void;
  onPinAndReference: () => void;
  onPinOnly: () => void;
  onCancel: () => void;
}) {
  return (
    <div className="mt-2 p-2.5 rounded-lg bg-[#090d1a] border border-cyan-500/40 space-y-2 text-xs">
      <div className="flex items-center justify-between text-[11px] font-semibold text-cyan-300">
        <span className="flex items-center gap-1.5">
          <MessageSquarePlus className="w-3.5 h-3.5" /> Annotate & Reference Output
        </span>
        <button type="button" onClick={onCancel} className="text-slate-400 hover:text-white cursor-pointer">
          <X className="w-3.5 h-3.5" />
        </button>
      </div>
      <div>
        <label className="block text-[10px] text-slate-400 mb-1">Referenced excerpt (highlight text or edit snippet)</label>
        <textarea
          rows={2}
          value={excerpt}
          onChange={(e) => onChangeExcerpt(e.target.value)}
          placeholder="Quoted snippet from this output..."
          className="w-full px-2.5 py-1.5 rounded bg-black/60 border border-white/10 font-mono text-[11px] text-slate-200 focus:outline-none focus:border-cyan-500"
        />
      </div>
      <div>
        <label className="block text-[10px] text-slate-400 mb-1">Annotation / instruction for agent</label>
        <input
          type="text"
          autoFocus
          value={note}
          onChange={(e) => onChangeNote(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              onPinAndReference();
            }
            if (e.key === "Escape") onCancel();
          }}
          placeholder="e.g. Keep this signature, or explain why this failed..."
          className="w-full px-2.5 py-1.5 rounded bg-black/60 border border-white/10 text-xs text-white focus:outline-none focus:border-cyan-500"
        />
      </div>
      <div className="flex flex-wrap items-center justify-end gap-2">
        <button
          type="button"
          onClick={onPinOnly}
          className="px-2.5 py-1 rounded bg-white/10 hover:bg-white/15 text-slate-200 text-[11px] font-medium cursor-pointer"
        >
          Pin Note Only
        </button>
        <button
          type="button"
          onClick={onPinAndReference}
          className="px-3 py-1 rounded bg-cyan-600 hover:bg-cyan-500 text-white text-[11px] font-semibold flex items-center gap-1 cursor-pointer"
        >
          <Quote className="w-3 h-3" /> Pin & Reference in Prompt
        </button>
      </div>
    </div>
  );
}

export function PinnedAnnotationsList({
  annotations,
  onAttachRef,
  onDelete,
}: {
  annotations: OutputAnnotation[];
  onAttachRef: (ann: OutputAnnotation) => void;
  onDelete: (id: string) => void;
}) {
  if (annotations.length === 0) return null;
  return (
    <div className="mt-2 space-y-1.5">
      {annotations.map((ann) => (
        <div
          key={ann.id}
          className="px-2.5 py-1.5 rounded-md bg-cyan-950/35 border border-cyan-500/30 text-[11px] flex items-start justify-between gap-2"
        >
          <div className="min-w-0 space-y-0.5">
            {ann.excerpt && (
              <div className="text-cyan-200/90 font-mono truncate">
                &ldquo;{ann.excerpt}&rdquo;
              </div>
            )}
            {ann.note && <div className="text-slate-200">{ann.note}</div>}
          </div>
          <div className="flex items-center gap-1 shrink-0">
            <button
              type="button"
              onClick={() => onAttachRef(ann)}
              title="Reference this annotation in prompt or steer input"
              className="px-1.5 py-0.5 rounded bg-cyan-600/30 hover:bg-cyan-600 text-cyan-200 hover:text-white text-[10px] font-semibold cursor-pointer"
            >
              @Ref
            </button>
            <button
              type="button"
              onClick={() => onDelete(ann.id)}
              title="Remove annotation"
              className="p-0.5 rounded text-slate-500 hover:text-rose-400 cursor-pointer"
            >
              <X className="w-3 h-3" />
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}

export function AttachedReferencesTray({
  refs,
  onRemove,
  onClear,
}: {
  refs: OutputAnnotation[];
  onRemove: (id: string) => void;
  onClear: () => void;
}) {
  if (refs.length === 0) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5 px-3 py-1.5 rounded-lg bg-cyan-950/40 border border-cyan-500/30 text-xs text-cyan-200">
      <Quote className="w-3.5 h-3.5 text-cyan-400 shrink-0" />
      <span className="font-semibold text-[11px]">Referenced ({refs.length}):</span>
      {refs.map((r) => (
        <span
          key={r.id}
          className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-white/10 text-white text-[11px] max-w-[280px]"
          title={r.note || r.excerpt}
        >
          <span className="font-mono text-cyan-300 shrink-0">#{r.targetIndex + 1}</span>
          <span className="truncate">{r.note || r.excerpt}</span>
          <button
            type="button"
            onClick={() => onRemove(r.id)}
            className="text-slate-400 hover:text-rose-300 cursor-pointer shrink-0"
          >
            <X className="w-3 h-3" />
          </button>
        </span>
      ))}
      <button
        type="button"
        onClick={onClear}
        className="ml-auto text-[10px] text-slate-400 hover:text-white cursor-pointer"
      >
        Clear
      </button>
    </div>
  );
}
