"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Editor, { DiffEditor } from "@monaco-editor/react";
import {
  File as FileIcon,
  Folder,
  FolderOpen,
  RefreshCw,
  Save,
  AlertCircle,
  X,
  Loader2,
  Eye,
  Code2,
  GitCompare,
  FilePlus,
  FolderPlus,
  Search,
  Trash2,
  Pencil,
} from "lucide-react";
import { authedFetch } from "@/lib/daemon";

interface FileEntry {
  name: string;
  path: string;
  type: "dir" | "file";
  size?: number;
}

interface GrepHit {
  path: string;
  line: number;
  text: string;
}

type ViewMode = "code" | "preview" | "diff";

const IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "gif", "webp", "ico"]);
const VIDEO_EXTS = new Set(["mp4", "webm"]);
const BINARY_PREVIEW_EXTS = new Set([...IMAGE_EXTS, ...VIDEO_EXTS, "pdf"]);

function getExt(path: string | null): string {
  if (!path) return "";
  return path.split(".").pop()?.toLowerCase() || "";
}

function parseCsvRows(text: string): string[][] {
  return text
    .split(/\r?\n/)
    .filter((l) => l.trim().length > 0)
    .slice(0, 200)
    .map((row) => row.split(",").map((c) => c.trim().replace(/^"|"$/g, "")));
}

function renderMarkdownBlocks(md: string) {
  const lines = md.split(/\r?\n/);
  const blocks: React.ReactNode[] = [];
  let inCode = false;
  let codeLines: string[] = [];

  lines.forEach((line, idx) => {
    if (line.trim().startsWith("```")) {
      if (inCode) {
        blocks.push(
          <pre key={`code-${idx}`} className="p-3 rounded-lg bg-black/60 border border-white/10 text-xs font-mono text-slate-200 overflow-x-auto my-2">
            {codeLines.join("\n")}
          </pre>
        );
        codeLines = [];
        inCode = false;
      } else {
        inCode = true;
      }
      return;
    }
    if (inCode) {
      codeLines.push(line);
      return;
    }
    if (line.startsWith("### ")) {
      blocks.push(<h3 key={idx} className="text-base font-bold text-white mt-4 mb-1">{line.slice(4)}</h3>);
    } else if (line.startsWith("## ")) {
      blocks.push(<h2 key={idx} className="text-lg font-bold text-white mt-5 mb-2 border-b border-white/10 pb-1">{line.slice(3)}</h2>);
    } else if (line.startsWith("# ")) {
      blocks.push(<h1 key={idx} className="text-xl font-extrabold text-white mt-4 mb-3">{line.slice(2)}</h1>);
    } else if (line.startsWith("> ")) {
      blocks.push(<blockquote key={idx} className="border-l-2 border-blue-500/60 pl-3 text-slate-300 italic my-2 text-sm">{line.slice(2)}</blockquote>);
    } else if (line.trim().startsWith("- ") || line.trim().startsWith("* ")) {
      blocks.push(<li key={idx} className="ml-5 list-disc text-sm text-slate-300 my-0.5">{line.trim().slice(2)}</li>);
    } else if (line.trim() === "---") {
      blocks.push(<hr key={idx} className="border-white/10 my-4" />);
    } else if (line.trim()) {
      blocks.push(<p key={idx} className="text-sm text-slate-300 leading-relaxed my-1.5">{line}</p>);
    }
  });
  return blocks;
}

export default function IdePage() {
  const [childrenByDir, setChildrenByDir] = useState<Record<string, FileEntry[]>>({});
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [loadingTree, setLoadingTree] = useState(true);
  const [activePath, setActivePath] = useState<string | null>(null);
  const [content, setContent] = useState("");
  const [savedContent, setSavedContent] = useState("");
  const [diffOriginal, setDiffOriginal] = useState("");
  const [rawBlobUrl, setRawBlobUrl] = useState<string | null>(null);
  const [viewMode, setViewMode] = useState<ViewMode>("code");

  const [status, setStatus] = useState<string>("");
  const [error, setError] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [pendingSwitchPath, setPendingSwitchPath] = useState<string | null>(null);

  // File management & search
  const [creatingKind, setCreatingKind] = useState<"file" | "dir" | null>(null);
  const [createName, setCreateName] = useState("");
  const [renamingPath, setRenamingPath] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [confirmDeletePath, setConfirmDeletePath] = useState<string | null>(null);

  const [quickOpenVisible, setQuickOpenVisible] = useState(false);
  const [quickQuery, setQuickQuery] = useState("");
  const [quickResults, setQuickResults] = useState<FileEntry[]>([]);

  const [grepVisible, setGrepVisible] = useState(false);
  const [grepQuery, setGrepQuery] = useState("");
  const [grepHits, setGrepHits] = useState<GrepHit[]>([]);
  const [grepBusy, setGrepBusy] = useState(false);

  const [sessionId] = useState<string | null>(() => {
    if (typeof window === "undefined") return null;
    return new URLSearchParams(window.location.search).get("session");
  });
  const [initialFile] = useState<string | null>(() => {
    if (typeof window === "undefined") return null;
    return new URLSearchParams(window.location.search).get("file");
  });

  const ext = getExt(activePath);
  const isBinaryPreview = BINARY_PREVIEW_EXTS.has(ext);
  const supportsRichPreview = isBinaryPreview || ext === "svg" || ext === "md" || ext === "mdx" || ext === "csv";
  const dirty = !isBinaryPreview && content !== savedContent;
  const saveRef = useRef<() => Promise<void>>(async () => {});
  const blobUrlRef = useRef<string | null>(null);

  useEffect(() => {
    return () => {
      if (blobUrlRef.current) URL.revokeObjectURL(blobUrlRef.current);
    };
  }, []);

  const loadDir = useCallback(
    async (dirPath = ".") => {
      if (dirPath === ".") setLoadingTree(true);
      try {
        const sessionParam = sessionId ? `&session_id=${encodeURIComponent(sessionId)}` : "";
        const resp = await authedFetch(`/files?path=${encodeURIComponent(dirPath)}${sessionParam}`);
        if (!resp.ok) {
          const body = await resp.json().catch(() => ({}));
          throw new Error(body.detail || resp.statusText);
        }
        const data = await resp.json();
        setChildrenByDir((prev) => ({ ...prev, [dirPath]: data.entries || [] }));
        setError("");
      } catch (e: unknown) {
        setError(`Failed to list files: ${e instanceof Error ? e.message : String(e)}`);
      } finally {
        if (dirPath === ".") setLoadingTree(false);
      }
    },
    [sessionId]
  );

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const sessionParam = sessionId ? `&session_id=${encodeURIComponent(sessionId)}` : "";
        const resp = await authedFetch(`/files?path=.${sessionParam}`);
        if (!active) return;
        if (!resp.ok) {
          const body = await resp.json().catch(() => ({}));
          throw new Error(body.detail || resp.statusText);
        }
        const data = await resp.json();
        if (active) {
          setChildrenByDir((prev) => ({ ...prev, ".": data.entries || [] }));
          setError("");
        }
      } catch (e: unknown) {
        if (active) setError(`Failed to list files: ${e instanceof Error ? e.message : String(e)}`);
      } finally {
        if (active) setLoadingTree(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [sessionId]);

  const loadFileContent = useCallback(
    async (path: string) => {
      const targetExt = getExt(path);
      const sessionParam = sessionId ? `&session_id=${encodeURIComponent(sessionId)}` : "";
      if (blobUrlRef.current) {
        URL.revokeObjectURL(blobUrlRef.current);
        blobUrlRef.current = null;
      }
      setRawBlobUrl(null);

      try {
        if (BINARY_PREVIEW_EXTS.has(targetExt) || targetExt === "svg") {
          const rawResp = await authedFetch(`/file/raw?path=${encodeURIComponent(path)}${sessionParam}`);
          if (!rawResp.ok) {
            const body = await rawResp.json().catch(() => ({}));
            throw new Error(body.detail || rawResp.statusText);
          }
          const blob = await rawResp.blob();
          const url = URL.createObjectURL(blob);
          blobUrlRef.current = url;
          setRawBlobUrl(url);
        }

        if (BINARY_PREVIEW_EXTS.has(targetExt)) {
          setActivePath(path);
          setContent("");
          setSavedContent("");
          setViewMode("preview");
          setPendingSwitchPath(null);
          setError("");
          return;
        }

        const resp = await authedFetch(`/file?path=${encodeURIComponent(path)}${sessionParam}`);
        if (!resp.ok) {
          const body = await resp.json().catch(() => ({}));
          throw new Error(body.detail || resp.statusText);
        }
        const data = await resp.json();
        setActivePath(data.path);
        setContent(data.content);
        setSavedContent(data.content);
        setViewMode(targetExt === "md" || targetExt === "mdx" || targetExt === "svg" || targetExt === "csv" ? "preview" : "code");
        setPendingSwitchPath(null);
        setStatus("");
        setError("");
      } catch (e: unknown) {
        setError(`Cannot open ${path}: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [sessionId]
  );

  useEffect(() => {
    if (!initialFile) return;
    let active = true;
    (async () => {
      await Promise.resolve();
      if (active) {
        await loadFileContent(initialFile);
      }
    })();
    return () => {
      active = false;
    };
  }, [initialFile, loadFileContent]);

  const openFile = (path: string) => {
    if (path === activePath) return;
    if (dirty) {
      setPendingSwitchPath(path);
      return;
    }
    void loadFileContent(path);
  };

  const openDiffMode = async () => {
    if (!activePath || isBinaryPreview) return;
    try {
      const sessionParam = sessionId ? `&session_id=${encodeURIComponent(sessionId)}` : "";
      const resp = await authedFetch(`/file/diff?path=${encodeURIComponent(activePath)}${sessionParam}`);
      if (resp.ok) {
        const data = await resp.json();
        setDiffOriginal(data.original || "");
      } else {
        setDiffOriginal(savedContent);
      }
      setViewMode("diff");
    } catch {
      setDiffOriginal(savedContent);
      setViewMode("diff");
    }
  };

  const saveFile = useCallback(async () => {
    if (!activePath || !dirty || saving) return;
    setSaving(true);
    try {
      const resp = await authedFetch("/file", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: activePath, content, session_id: sessionId || undefined }),
      });
      if (!resp.ok) {
        const body = await resp.json().catch(() => ({}));
        throw new Error(body.detail || resp.statusText);
      }
      setSavedContent(content);
      setStatus(`Saved ${activePath}`);
      setTimeout(() => setStatus(""), 2500);
    } catch (e: unknown) {
      setError(`Save failed: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setSaving(false);
    }
  }, [activePath, content, dirty, saving, sessionId]);

  useEffect(() => {
    saveRef.current = saveFile;
  }, [saveFile]);

  // Shortcuts: Ctrl/Cmd+S (save), Ctrl/Cmd+P (quick open), Ctrl/Cmd+Shift+F (grep)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        void saveRef.current();
      } else if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.key.toLowerCase() === "p") {
        e.preventDefault();
        setQuickOpenVisible(true);
      } else if ((e.metaKey || e.ctrlKey) && e.shiftKey && e.key.toLowerCase() === "f") {
        e.preventDefault();
        setGrepVisible((v) => !v);
      } else if (e.key === "Escape") {
        setQuickOpenVisible(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  // Quick-Open search query
  useEffect(() => {
    if (!quickOpenVisible) return;
    let active = true;
    (async () => {
      try {
        const sessionParam = sessionId ? `&session_id=${encodeURIComponent(sessionId)}` : "";
        const resp = await authedFetch(`/files/search?q=${encodeURIComponent(quickQuery)}${sessionParam}`);
        if (active && resp.ok) {
          const data = await resp.json();
          setQuickResults(data.entries || []);
        }
      } catch {
        // ignore
      }
    })();
    return () => {
      active = false;
    };
  }, [quickOpenVisible, quickQuery, sessionId]);

  useEffect(() => {
    if (!dirty) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [dirty]);

  const handleCreateEntry = async () => {
    const clean = createName.trim();
    if (!clean || !creatingKind) return;
    try {
      const resp = await authedFetch("/file/create", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: clean, kind: creatingKind, content: "", session_id: sessionId || undefined }),
      });
      if (!resp.ok) {
        const body = await resp.json().catch(() => ({}));
        throw new Error(body.detail || resp.statusText);
      }
      setCreatingKind(null);
      setCreateName("");
      await loadDir(".");
      if (creatingKind === "file") {
        await loadFileContent(clean);
      }
    } catch (e: unknown) {
      setError(`Create failed: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const handleRenameEntry = async () => {
    if (!renamingPath || !renameValue.trim() || renameValue.trim() === renamingPath) {
      setRenamingPath(null);
      return;
    }
    try {
      const resp = await authedFetch("/file/rename", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          old_path: renamingPath,
          new_path: renameValue.trim(),
          session_id: sessionId || undefined,
        }),
      });
      if (!resp.ok) {
        const body = await resp.json().catch(() => ({}));
        throw new Error(body.detail || resp.statusText);
      }
      if (activePath === renamingPath) setActivePath(renameValue.trim());
      setRenamingPath(null);
      await loadDir(".");
    } catch (e: unknown) {
      setError(`Rename failed: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const handleDeleteEntry = async (targetPath: string) => {
    try {
      const sessionParam = sessionId ? `&session_id=${encodeURIComponent(sessionId)}` : "";
      const resp = await authedFetch(`/file?path=${encodeURIComponent(targetPath)}${sessionParam}`, {
        method: "DELETE",
      });
      if (!resp.ok) {
        const body = await resp.json().catch(() => ({}));
        throw new Error(body.detail || resp.statusText);
      }
      if (activePath === targetPath) {
        setActivePath(null);
        setContent("");
        setSavedContent("");
      }
      setConfirmDeletePath(null);
      await loadDir(".");
    } catch (e: unknown) {
      setError(`Delete failed: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const runWorkspaceGrep = async () => {
    if (!grepQuery.trim()) return;
    setGrepBusy(true);
    try {
      const sessionParam = sessionId ? `&session_id=${encodeURIComponent(sessionId)}` : "";
      const resp = await authedFetch(`/files/grep?q=${encodeURIComponent(grepQuery)}${sessionParam}`);
      if (resp.ok) {
        const data = await resp.json();
        setGrepHits(data.matches || []);
      }
    } finally {
      setGrepBusy(false);
    }
  };

  const toggleDir = (dirPath: string) => {
    const isExpanded = expanded.has(dirPath);
    const next = new Set(expanded);
    if (isExpanded) {
      next.delete(dirPath);
    } else {
      next.add(dirPath);
      if (!childrenByDir[dirPath]) {
        void loadDir(dirPath);
      }
    }
    setExpanded(next);
  };

  const renderTree = (dirPath: string, depth: number) => {
    const entries = childrenByDir[dirPath] || [];
    return entries.map((entry) => {
      const isDir = entry.type === "dir";
      const isExpanded = isDir && expanded.has(entry.path);
      return (
        <div key={entry.path}>
          <div className="group flex items-center gap-1 pr-1">
            {renamingPath === entry.path ? (
              <input
                autoFocus
                value={renameValue}
                onChange={(e) => setRenameValue(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void handleRenameEntry();
                  if (e.key === "Escape") setRenamingPath(null);
                }}
                onBlur={() => void handleRenameEntry()}
                style={{ marginLeft: `${8 + depth * 14}px` }}
                className="flex-1 px-2 py-0.5 rounded bg-black/80 border border-blue-500 text-white text-xs font-mono"
              />
            ) : (
              <button
                type="button"
                onClick={() => (isDir ? toggleDir(entry.path) : openFile(entry.path))}
                style={{ paddingLeft: `${8 + depth * 14}px` }}
                className={`flex-1 min-w-0 text-left pr-1 py-1 rounded-md flex items-center gap-1.5 hover:bg-white/5 cursor-pointer transition-colors ${
                  activePath === entry.path ? "bg-blue-600/20 text-blue-300" : "text-slate-300"
                }`}
              >
                {isDir ? (
                  isExpanded ? (
                    <FolderOpen className="w-3.5 h-3.5 text-indigo-400 shrink-0" />
                  ) : (
                    <Folder className="w-3.5 h-3.5 text-indigo-400 shrink-0" />
                  )
                ) : (
                  <FileIcon className="w-3.5 h-3.5 text-slate-500 shrink-0" />
                )}
                <span className="truncate">{entry.name}</span>
              </button>
            )}

            {confirmDeletePath === entry.path ? (
              <button
                type="button"
                onClick={() => void handleDeleteEntry(entry.path)}
                className="px-1.5 py-0.5 rounded bg-rose-600 text-white text-[10px] font-sans shrink-0 cursor-pointer"
              >
                Confirm
              </button>
            ) : (
              <div className="hidden group-hover:flex items-center gap-0.5 shrink-0">
                <button
                  type="button"
                  title="Rename"
                  onClick={() => {
                    setRenamingPath(entry.path);
                    setRenameValue(entry.path);
                  }}
                  className="p-1 text-slate-500 hover:text-white cursor-pointer"
                >
                  <Pencil className="w-3 h-3" />
                </button>
                <button
                  type="button"
                  title="Delete"
                  onClick={() => setConfirmDeletePath(entry.path)}
                  className="p-1 text-slate-500 hover:text-rose-400 cursor-pointer"
                >
                  <Trash2 className="w-3 h-3" />
                </button>
              </div>
            )}
          </div>
          {isExpanded && renderTree(entry.path, depth + 1)}
        </div>
      );
    });
  };

  const rootEntries = childrenByDir["."] || [];
  const language = activePath ? detectLanguage(activePath) : "plaintext";

  return (
    <div className="flex-1 flex flex-col min-h-[calc(100dvh-116px)] p-4 sm:p-6 gap-4 max-w-[1600px] mx-auto w-full">
      <div className="flex flex-wrap items-center justify-between gap-3 p-4 rounded-xl bg-white/5 border border-white/10 backdrop-blur-md">
        <div className="flex items-center gap-3 min-w-0">
          <div className="p-2 rounded-lg bg-indigo-500/10 border border-indigo-500/20 text-indigo-400 shrink-0">
            <FileIcon className="w-5 h-5" />
          </div>
          <div className="min-w-0">
            <h2 className="text-sm font-bold text-white">Workspace IDE &amp; Rich File Viewer</h2>
            <p className="text-xs text-slate-400 truncate">
              <kbd className="px-1 py-0.5 rounded bg-white/10 text-[10px]">Ctrl+P</kbd> Quick Open ·{" "}
              <kbd className="px-1 py-0.5 rounded bg-white/10 text-[10px]">Ctrl+S</kbd> Save
              {activePath && (
                <>
                  {" "}· <span className="text-slate-200 font-mono">{activePath}</span>
                  {dirty && <span className="text-amber-400 font-bold"> •</span>}
                </>
              )}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2 shrink-0">
          {activePath && (
            <div className="flex items-center rounded-md border border-white/10 bg-black/40 p-0.5 text-xs">
              {!isBinaryPreview && (
                <button
                  type="button"
                  onClick={() => setViewMode("code")}
                  className={`px-2.5 py-1 rounded flex items-center gap-1 cursor-pointer ${
                    viewMode === "code" ? "bg-blue-600 text-white" : "text-slate-400 hover:text-white"
                  }`}
                >
                  <Code2 className="w-3 h-3" /> Code
                </button>
              )}
              {supportsRichPreview && (
                <button
                  type="button"
                  onClick={() => setViewMode("preview")}
                  className={`px-2.5 py-1 rounded flex items-center gap-1 cursor-pointer ${
                    viewMode === "preview" ? "bg-indigo-600 text-white" : "text-slate-400 hover:text-white"
                  }`}
                >
                  <Eye className="w-3 h-3" /> Preview
                </button>
              )}
              {!isBinaryPreview && (
                <button
                  type="button"
                  onClick={() => void openDiffMode()}
                  className={`px-2.5 py-1 rounded flex items-center gap-1 cursor-pointer ${
                    viewMode === "diff" ? "bg-amber-600 text-white" : "text-slate-400 hover:text-white"
                  }`}
                >
                  <GitCompare className="w-3 h-3" /> Git Diff
                </button>
              )}
            </div>
          )}

          <button
            type="button"
            onClick={() => setQuickOpenVisible(true)}
            className="text-xs text-slate-300 hover:text-white flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-white/5 border border-white/10 cursor-pointer"
          >
            <Search className="w-3 h-3" /> Quick Open
          </button>
          <button
            type="button"
            onClick={() => void loadDir(".")}
            className="text-xs text-slate-300 hover:text-white flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-white/5 border border-white/10 cursor-pointer"
          >
            <RefreshCw className={`w-3 h-3 ${loadingTree ? "animate-spin" : ""}`} /> Refresh
          </button>
          {!isBinaryPreview && (
            <button
              type="button"
              onClick={() => void saveFile()}
              disabled={!dirty || saving}
              className={`text-xs font-semibold px-4 py-1.5 rounded-md flex items-center gap-1.5 transition-all ${
                dirty
                  ? "bg-blue-600 hover:bg-blue-500 text-white cursor-pointer"
                  : "bg-white/5 text-slate-500 cursor-not-allowed"
              }`}
            >
              <Save className="w-3.5 h-3.5" /> {saving ? "Saving…" : "Save"}
            </button>
          )}
        </div>
      </div>

      {quickOpenVisible && (
        <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-sm flex items-start justify-center pt-20 px-4">
          <div className="w-full max-w-lg rounded-2xl bg-[#090d1a] border border-white/15 shadow-2xl overflow-hidden">
            <div className="flex items-center gap-2 px-4 py-3 border-b border-white/10">
              <Search className="w-4 h-4 text-slate-400" />
              <input
                autoFocus
                type="text"
                value={quickQuery}
                onChange={(e) => setQuickQuery(e.target.value)}
                placeholder="Jump to workspace file by path…"
                className="flex-1 bg-transparent text-sm text-white focus:outline-none font-mono"
              />
              <button type="button" onClick={() => setQuickOpenVisible(false)} className="text-slate-400 hover:text-white">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="max-h-72 overflow-y-auto p-2 space-y-1">
              {quickResults.map((r) => (
                <button
                  key={r.path}
                  type="button"
                  onClick={() => {
                    setQuickOpenVisible(false);
                    openFile(r.path);
                  }}
                  className="w-full text-left px-3 py-2 rounded-lg hover:bg-blue-600/20 text-xs font-mono text-slate-200 flex items-center gap-2 cursor-pointer"
                >
                  <FileIcon className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                  <span className="truncate">{r.path}</span>
                </button>
              ))}
              {quickResults.length === 0 && (
                <p className="text-xs text-slate-500 p-4 text-center">No matching files.</p>
              )}
            </div>
          </div>
        </div>
      )}

      {pendingSwitchPath && (
        <div role="alert" className="p-3 rounded-xl bg-amber-500/10 border border-amber-500/30 text-xs text-amber-200 flex flex-wrap items-center justify-between gap-2 animate-fade-in">
          <span>
            You have unsaved changes in <strong className="font-mono">{activePath}</strong>. Discard them and open{" "}
            <strong className="font-mono">{pendingSwitchPath}</strong>?
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setPendingSwitchPath(null)}
              className="px-2.5 py-1 rounded bg-white/10 hover:bg-white/20 text-white cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => void loadFileContent(pendingSwitchPath)}
              className="px-2.5 py-1 rounded bg-amber-600 hover:bg-amber-500 text-white font-semibold cursor-pointer"
            >
              Discard &amp; Open
            </button>
          </div>
        </div>
      )}

      {(error || status) && (
        <div
          role={error ? "alert" : "status"}
          className={`p-2.5 rounded-lg text-xs flex items-center gap-2 ${
            error
              ? "bg-rose-900/20 border border-rose-500/30 text-rose-300"
              : "bg-emerald-900/20 border border-emerald-500/30 text-emerald-300"
          }`}
        >
          {error ? <AlertCircle className="w-3.5 h-3.5 shrink-0" /> : <Save className="w-3.5 h-3.5 shrink-0" />}
          <span>{error || status}</span>
          <button
            type="button"
            aria-label="Dismiss notification"
            onClick={() => {
              setError("");
              setStatus("");
            }}
            className="ml-auto cursor-pointer"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      <div className="flex-1 grid grid-cols-1 lg:grid-cols-12 gap-4 min-h-0">
        {/* Sidebar: File Tree + Workspace Grep */}
        <div className="lg:col-span-3 rounded-xl bg-[#03060f]/90 border border-white/10 overflow-hidden flex flex-col max-h-[75dvh] lg:max-h-none">
          <div className="flex items-center justify-between px-3 py-2 border-b border-white/10 bg-white/5 text-[11px] font-semibold text-slate-300">
            <span>{grepVisible ? "Workspace Search" : "Explorer"}</span>
            <div className="flex items-center gap-1">
              <button
                type="button"
                title="New File"
                onClick={() => {
                  setCreatingKind("file");
                  setCreateName("");
                }}
                className="p-1 rounded hover:bg-white/10 text-slate-400 hover:text-white cursor-pointer"
              >
                <FilePlus className="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                title="New Folder"
                onClick={() => {
                  setCreatingKind("dir");
                  setCreateName("");
                }}
                className="p-1 rounded hover:bg-white/10 text-slate-400 hover:text-white cursor-pointer"
              >
                <FolderPlus className="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                title="Search Code (Ctrl+Shift+F)"
                onClick={() => setGrepVisible((v) => !v)}
                className={`p-1 rounded cursor-pointer ${
                  grepVisible ? "bg-blue-600/30 text-blue-300" : "hover:bg-white/10 text-slate-400 hover:text-white"
                }`}
              >
                <Search className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>

          {creatingKind && (
            <div className="p-2 border-b border-white/10 bg-black/40 flex gap-1">
              <input
                autoFocus
                type="text"
                value={createName}
                onChange={(e) => setCreateName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void handleCreateEntry();
                  if (e.key === "Escape") setCreatingKind(null);
                }}
                placeholder={creatingKind === "dir" ? "folder/path" : "path/to/file.ts"}
                className="flex-1 px-2 py-1 rounded bg-black/60 border border-blue-500 text-white text-xs font-mono"
              />
              <button
                type="button"
                onClick={() => void handleCreateEntry()}
                className="px-2 py-1 rounded bg-blue-600 text-white text-xs cursor-pointer"
              >
                Add
              </button>
            </div>
          )}

          {grepVisible ? (
            <div className="flex-1 flex flex-col min-h-0 p-2 gap-2">
              <div className="flex gap-1">
                <input
                  type="text"
                  value={grepQuery}
                  onChange={(e) => setGrepQuery(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && void runWorkspaceGrep()}
                  placeholder="Grep term…"
                  className="flex-1 px-2.5 py-1.5 rounded bg-black/60 border border-white/10 text-white text-xs font-mono"
                />
                <button
                  type="button"
                  onClick={() => void runWorkspaceGrep()}
                  disabled={grepBusy}
                  className="px-2.5 py-1.5 rounded bg-blue-600 text-white text-xs cursor-pointer"
                >
                  {grepBusy ? "…" : "Go"}
                </button>
              </div>
              <div className="flex-1 overflow-y-auto space-y-1 font-mono text-[11px]">
                {grepHits.map((h, idx) => (
                  <button
                    key={idx}
                    type="button"
                    onClick={() => openFile(h.path)}
                    className="w-full text-left p-2 rounded hover:bg-white/5 border border-white/5 cursor-pointer"
                  >
                    <div className="text-blue-300 truncate">
                      {h.path}:{h.line}
                    </div>
                    <div className="text-slate-400 truncate">{h.text}</div>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="flex-1 overflow-y-auto p-2 font-mono text-xs">
              {loadingTree ? (
                <div className="flex items-center gap-2 text-slate-400 p-3">
                  <Loader2 className="w-3.5 h-3.5 animate-spin" /> Loading workspace…
                </div>
              ) : rootEntries.length === 0 ? (
                <p className="text-slate-500 p-2">Workspace is empty.</p>
              ) : (
                renderTree(".", 0)
              )}
            </div>
          )}
        </div>

        {/* Viewer / Editor */}
        <div className="lg:col-span-9 rounded-xl bg-[#03060f]/90 border border-white/10 overflow-hidden min-h-[460px] flex flex-col">
          {activePath ? (
            viewMode === "preview" && supportsRichPreview ? (
              <div className="flex-1 overflow-auto p-6">
                {(IMAGE_EXTS.has(ext) || ext === "svg") && rawBlobUrl && (
                  <div className="flex flex-col items-center justify-center min-h-[380px] rounded-xl border border-white/10 bg-[radial-gradient(#1e293b_1px,transparent_1px)] [background-size:16px_16px] p-6">
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img src={rawBlobUrl} alt={activePath} className="max-w-full max-h-[65dvh] rounded shadow-xl" />
                  </div>
                )}
                {VIDEO_EXTS.has(ext) && rawBlobUrl && (
                  <div className="flex items-center justify-center min-h-[380px]">
                    <video src={rawBlobUrl} controls className="max-w-full max-h-[65dvh] rounded-xl border border-white/10" />
                  </div>
                )}
                {ext === "pdf" && rawBlobUrl && (
                  <iframe src={rawBlobUrl} title={activePath} className="w-full h-[68dvh] rounded-lg border border-white/10 bg-white" />
                )}
                {(ext === "md" || ext === "mdx") && (
                  <article className="max-w-3xl mx-auto">{renderMarkdownBlocks(content)}</article>
                )}
                {ext === "csv" && (
                  <div className="overflow-x-auto border border-white/10 rounded-lg">
                    <table className="w-full text-left text-xs font-mono">
                      <tbody>
                        {parseCsvRows(content).map((row, rIdx) => (
                          <tr key={rIdx} className={rIdx === 0 ? "bg-white/10 font-bold text-white" : "border-t border-white/5 text-slate-300"}>
                            {row.map((cell, cIdx) => (
                              <td key={cIdx} className="px-3 py-1.5 border-r border-white/5 last:border-r-0">
                                {cell}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            ) : viewMode === "diff" ? (
              <DiffEditor
                height="100%"
                language={language}
                theme="vs-dark"
                original={diffOriginal}
                modified={content}
                options={{ readOnly: true, renderSideBySide: true, fontSize: 13, automaticLayout: true }}
              />
            ) : (
              <Editor
                height="100%"
                language={language}
                theme="vs-dark"
                value={content}
                onChange={(v) => setContent(v ?? "")}
                onMount={(editor, monaco) => {
                  editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, () => {
                    void saveRef.current();
                  });
                }}
                options={{
                  fontSize: 13,
                  minimap: { enabled: true },
                  scrollBeyondLastLine: false,
                  automaticLayout: true,
                  tabSize: 4,
                }}
              />
            )
          ) : (
            <div className="h-full flex flex-col items-center justify-center text-slate-500 gap-2 p-6 text-center">
              <FileIcon className="w-8 h-8 opacity-40" />
              <p className="text-xs">Select any text, image, SVG, Markdown, CSV, video, or PDF file from the tree.</p>
              <p className="text-[10px] text-slate-600">
                Press Ctrl+P to quick-open files, Ctrl+Shift+F to grep, or switch to Git Diff to inspect changes.
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function detectLanguage(path: string): string {
  const ext = path.split(".").pop()?.toLowerCase() || "";
  const map: Record<string, string> = {
    py: "python",
    ts: "typescript",
    tsx: "typescript",
    js: "javascript",
    jsx: "javascript",
    json: "json",
    md: "markdown",
    mdx: "markdown",
    svg: "xml",
    yml: "yaml",
    yaml: "yaml",
    toml: "ini",
    html: "html",
    css: "css",
    scss: "scss",
    sh: "shell",
    ps1: "powershell",
    rs: "rust",
    go: "go",
    java: "java",
    c: "c",
    h: "c",
    cpp: "cpp",
    hpp: "cpp",
    sql: "sql",
    ini: "ini",
    cfg: "ini",
  };
  return map[ext] || "plaintext";
}
