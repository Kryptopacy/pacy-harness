"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import Link from "next/link";
import {
  Terminal,
  Play,
  Cpu,
  Sparkles,
  Folder,
  CheckCircle,
  AlertCircle,
  Image as ImageIcon,
  Video,
  Layers,
  RefreshCw,
  GitBranch,
  Compass,
  ListPlus,
  Square,
  Wrench,
  GitFork,
  Mic,
  MicOff,
  ChevronDown,
  Plus,
  Globe,
  RotateCcw,
  Bot,
  MessageSquarePlus,
} from "lucide-react";
import { authedFetch, daemonWsUrl } from "@/lib/daemon";
import { getCredential } from "@/lib/auth";
import type {
  AgentEvent,
  BrowserState,
  GitDiffData,
  OutputAnnotation,
  SessionItem,
  UsageInfo,
} from "@/components/console/types";
import { LiveBrowserPane, type BrowserPaneAction } from "@/components/console/LiveBrowserPane";
import { ReviewDiffPanel } from "@/components/console/ReviewDiffPanel";
import { ApprovalGate, impactStyle } from "@/components/console/ApprovalGate";
import {
  AnnotationComposer,
  AttachedReferencesTray,
  PinnedAnnotationsList,
  formatPromptWithRefs,
} from "@/components/console/OutputAnnotator";

export default function AgentConsole() {
  const [prompt, setPrompt] = useState("");
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [isRunning, setIsRunning] = useState(false);
  const [isConnected, setIsConnected] = useState(false);
  const [activeTab, setActiveTab] = useState<"stream" | "tools" | "media" | "browser" | "review">("stream");
  const [streamText, setStreamText] = useState("");
  const [reasoningText, setReasoningText] = useState("");
  const [browserState, setBrowserState] = useState<BrowserState | null>(null);
  const [browserUrlInput, setBrowserUrlInput] = useState("http://localhost:3000");
  const [browserMode, setBrowserMode] = useState<"playwright" | "iframe">("playwright");
  const [browserBusy, setBrowserBusy] = useState(false);
  const [browserError, setBrowserError] = useState("");
  const [usageInfo, setUsageInfo] = useState<UsageInfo | null>(null);
  const [mcpCount, setMcpCount] = useState<number>(0);
  const [pendingApproval, setPendingApproval] = useState<AgentEvent | null>(null);
  const [policy, setPolicy] = useState<"safe_coding" | "full_access">("full_access");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [resume, setResume] = useState(false);
  const [followUpQueue, setFollowUpQueue] = useState<string[]>([]);
  const [steerNotice, setSteerNotice] = useState<string | null>(null);
  const [annotations, setAnnotations] = useState<OutputAnnotation[]>([]);
  const [attachedRefs, setAttachedRefs] = useState<OutputAnnotation[]>([]);
  const [draftAnnotation, setDraftAnnotation] = useState<{
    targetIndex: number;
    targetKind: "assistant_message" | "tool_call_end";
    excerpt: string;
    note: string;
  } | null>(null);
  const [selectionHint, setSelectionHint] = useState<{
    targetIndex: number;
    targetKind: "assistant_message" | "tool_call_end";
    text: string;
  } | null>(null);

  // Sessions and Worktrees
  const [sessionsList, setSessionsList] = useState<SessionItem[]>([]);
  const [sessionsDropdownOpen, setSessionsDropdownOpen] = useState(false);
  const [daemonModel, setDaemonModel] = useState<string>("Qwen/Qwen2.5-Coder-32B-Instruct");
  const [customModelName, setCustomModelName] = useState<string | null>(null);

  // Voice speech-to-text
  const [isListening, setIsListening] = useState(false);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const recognitionRef = useRef<any>(null);

  // Review / Diff state
  const [diffData, setDiffData] = useState<GitDiffData | null>(null);
  const [isLoadingDiff, setIsLoadingDiff] = useState(false);
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [prModalOpen, setPrModalOpen] = useState(false);
  const [prTitle, setPrTitle] = useState("");
  const [prBody, setPrBody] = useState("");
  const [isCreatingPR, setIsCreatingPR] = useState(false);
  const [prResult, setPrResult] = useState<{ status: string; url?: string; message?: string; title?: string; branch?: string } | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const sessionsMenuRef = useRef<HTMLDivElement>(null);
  const sessionIdRef = useRef<string | null>(null);
  const prTitleRef = useRef<string>("");
  useEffect(() => {
    sessionIdRef.current = sessionId;
    prTitleRef.current = prTitle;
  }, [sessionId, prTitle]);

  // Outside-click and Escape key dismissal for Sessions dropdown
  useEffect(() => {
    if (!sessionsDropdownOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      if (sessionsMenuRef.current && !sessionsMenuRef.current.contains(e.target as Node)) {
        setSessionsDropdownOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setSessionsDropdownOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [sessionsDropdownOpen]);

  const fetchDiff = useCallback(async (overrideSessionId?: string | null) => {
    await Promise.resolve();
    setIsLoadingDiff(true);
    try {
      const sid = overrideSessionId !== undefined ? overrideSessionId : sessionIdRef.current;
      const url = sid ? `/git/diff?session_id=${encodeURIComponent(sid)}` : "/git/diff";
      const resp = await authedFetch(url);
      if (resp.ok) {
        const data: GitDiffData = await resp.json();
        setDiffData(data);
        if (data.branch && !prTitleRef.current) {
          setPrTitle(`TOWIU: Autonomous update on ${data.branch}`);
        }
      }
    } catch (err) {
      console.error("Failed to fetch git diff", err);
    } finally {
      setIsLoadingDiff(false);
    }
  }, []);

  const fetchSessions = useCallback(async () => {
    try {
      const resp = await authedFetch("/sessions");
      if (resp.ok) {
        const data = await resp.json();
        setSessionsList(data.sessions || []);
      }
    } catch (err) {
      console.error("Failed to fetch sessions", err);
    }
  }, []);

  useEffect(() => {
    let active = true;
    (async () => {
      await Promise.resolve();
      if (!active) return;
      if (typeof window !== "undefined") {
        const m = localStorage.getItem("pacy_byok_model_name");
        if (m) setCustomModelName(m);
        const savedPolicy = localStorage.getItem("pacy_access_policy");
        if (savedPolicy === "safe_coding" || savedPolicy === "safe") {
          setPolicy("safe_coding");
        }
      }
      await fetchSessions();
      try {
        const [healthResp, mcpResp] = await Promise.all([
          authedFetch("/health"),
          authedFetch("/mcp/servers").catch(() => null),
        ]);
        if (active && healthResp.ok) {
          const data = await healthResp.json();
          if (data.model) setDaemonModel(data.model);
        }
        if (active && mcpResp && mcpResp.ok) {
          const mdata = await mcpResp.json();
          setMcpCount(Object.keys(mdata.servers || {}).length);
        }
      } catch {
        // ignore
      }
    })();
    return () => {
      active = false;
    };
  }, [fetchSessions]);

  useEffect(() => {
    let disposed = false;
    let ws: WebSocket | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let heartbeatTimer: ReturnType<typeof setInterval> | null = null;
    let retryDelay = 1000;

    const connect = async () => {
      const token = await getCredential();
      if (disposed) return;
      ws = new WebSocket(`${daemonWsUrl()}${token ? `?token=${encodeURIComponent(token)}` : ""}`);
      wsRef.current = ws;

      ws.onopen = () => {
        if (disposed) return;
        retryDelay = 1000;
        setIsConnected(true);
        if (heartbeatTimer) clearInterval(heartbeatTimer);
        heartbeatTimer = setInterval(() => {
          if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ action: "ping" }));
          }
        }, 30000);
      };

      ws.onclose = () => {
        if (heartbeatTimer) {
          clearInterval(heartbeatTimer);
          heartbeatTimer = null;
        }
        if (disposed) return;
        setIsConnected(false);
        setIsRunning(false);
        setPendingApproval(null);
        reconnectTimer = setTimeout(() => {
          retryDelay = Math.min(retryDelay * 1.5, 10000);
          connect();
        }, retryDelay);
      };

      ws.onmessage = (event) => {
        try {
          const data: AgentEvent = JSON.parse(event.data);
          if (data.type === "pong") return;
          if (data.type === "usage_update") {
            setUsageInfo({
              prompt_tokens: data.prompt_tokens || 0,
              completion_tokens: data.completion_tokens || 0,
              cached_tokens: data.cached_tokens || 0,
              context_window: data.context_window || 65536,
              utilization_pct: data.utilization_pct || 0,
            });
            return;
          }
          if (data.type === "browser_state" && data.state) {
            setBrowserState(data.state);
            if (data.state.url) setBrowserUrlInput(data.state.url);
            return;
          }
          if (data.type === "reasoning_delta") {
            setReasoningText((prev) => prev + (data.content || ""));
            return;
          }
          if (data.type === "assistant_delta") {
            setStreamText((prev) => prev + (data.content || ""));
            return;
          }
          if (data.type === "assistant_message") {
            setStreamText("");
            setReasoningText("");
          }
          if (data.type === "session_start") {
            setSessionId(data.session_id || null);
            fetchSessions();
          }
          if (data.type === "session_switched") {
            setSessionId(data.session_id || null);
            if (data.events) {
              setEvents(data.events);
              const restoredAnns: OutputAnnotation[] = data.events
                .filter((e: AgentEvent) => e.type === "annotation_added" && typeof e.target_index === "number")
                .map((e: AgentEvent, i: number) => ({
                  id: e.id || `ann_restored_${i}`,
                  targetIndex: e.target_index!,
                  targetKind: e.target_kind || "assistant_message",
                  excerpt: e.excerpt || "",
                  note: e.note || "",
                  createdAt: Date.now(),
                }));
              setAnnotations(restoredAnns);
            }
            return;
          }
          if (data.type === "annotation_added" && typeof data.target_index === "number") {
            const ann: OutputAnnotation = {
              id: data.id || `ann_${Date.now()}`,
              targetIndex: data.target_index,
              targetKind: data.target_kind || "assistant_message",
              excerpt: data.excerpt || "",
              note: data.note || "",
              createdAt: Date.now(),
            };
            setAnnotations((prev) => (prev.some((a) => a.id === ann.id) ? prev : [...prev, ann]));
            return;
          }
          if (data.type === "approval_request") {
            setPendingApproval(data);
            if (typeof window !== "undefined" && "Notification" in window && Notification.permission === "granted" && document.hidden) {
              new Notification("TOWIU: Approval Required", {
                body: `Action '${data.tool}' requires your confirmation.`,
              });
            }
          }
          if (data.type === "approval_expired" || data.type === "tool_call_end") {
            setPendingApproval(null);
          }
          if (data.type === "steer_injected") {
            setSteerNotice(data.content || "Directive applied");
            setTimeout(() => setSteerNotice(null), 4000);
          }
          if (data.type === "follow_up_queued") {
            if (data.prompt) {
              setFollowUpQueue((prev) => [...prev, data.prompt!]);
            }
          }
          if (data.type === "follow_up_started") {
            setFollowUpQueue((prev) => prev.slice(1));
          }

          setEvents((prev) => [...prev, data]);

          if (data.type === "complete" || data.type === "error") {
            setIsRunning(false);
            setFollowUpQueue([]);
            fetchDiff(data.session_id);
            fetchSessions();
          }
        } catch (err) {
          console.error("WS Parse error", err);
        }
      };
    };

    connect();

    return () => {
      disposed = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (heartbeatTimer) clearInterval(heartbeatTimer);
      recognitionRef.current?.stop();
      ws?.close();
    };
  }, [fetchDiff, fetchSessions]);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [events, streamText, reasoningText]);

  const respondApproval = (approved: boolean) => {
    if (!pendingApproval || !wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
    wsRef.current.send(JSON.stringify({
      action: "approval_response",
      call_id: pendingApproval.call_id,
      approved,
    }));
    setPendingApproval(null);
  };

  const handleCancel = () => {
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
    wsRef.current.send(JSON.stringify({ action: "cancel" }));
  };

  const handleSwitchSession = (targetSid: string) => {
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
    setSessionId(targetSid);
    setEvents([]);
    setAnnotations([]);
    setAttachedRefs([]);
    setDraftAnnotation(null);
    setSelectionHint(null);
    setStreamText("");
    setReasoningText("");
    wsRef.current.send(JSON.stringify({
      action: "switch_session",
      session_id: targetSid,
    }));
    setSessionsDropdownOpen(false);
  };

  const handleCreateSession = async (worktree = false) => {
    try {
      const resp = await authedFetch("/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ worktree }),
      });
      if (resp.ok) {
        const data = await resp.json();
        handleSwitchSession(data.session_id);
        fetchSessions();
      }
    } catch (err) {
      console.error("Failed to create session", err);
    }
  };

  const handleForkSession = async (eventIndex: number) => {
    if (!sessionId) return;
    try {
      const resp = await authedFetch("/session/fork", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: sessionId,
          event_index: eventIndex,
        }),
      });
      if (resp.ok) {
        const data = await resp.json();
        handleSwitchSession(data.child_session_id);
        fetchSessions();
      }
    } catch (err) {
      console.error("Failed to fork session", err);
    }
  };

  const toggleVoiceRecognition = () => {
    if (typeof window === "undefined") return;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const SpeechRecognition = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SpeechRecognition) {
      setSteerNotice("Speech recognition is not supported in this browser (use Chrome, Edge, or Safari).");
      setTimeout(() => setSteerNotice(null), 4000);
      return;
    }

    if (isListening) {
      recognitionRef.current?.stop();
      setIsListening(false);
      return;
    }

    const recognition = new SpeechRecognition();
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.lang = "en-US";

    const basePrompt = prompt;
    let finalTranscript = "";

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    recognition.onresult = (e: any) => {
      let interimTranscript = "";
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const item = e.results[i];
        if (item.isFinal) {
          finalTranscript += item[0].transcript + " ";
        } else {
          interimTranscript += item[0].transcript;
        }
      }
      const full = `${basePrompt ? `${basePrompt.trim()} ` : ""}${finalTranscript}${interimTranscript}`.trim();
      setPrompt(full);
    };

    recognition.onerror = () => setIsListening(false);
    recognition.onend = () => setIsListening(false);

    recognition.start();
    recognitionRef.current = recognition;
    setIsListening(true);
  };

  const buildChatPayload = (taskText: string) => {
    const byokBaseUrl = localStorage.getItem("pacy_byok_base_url");
    const byokApiKey = localStorage.getItem("pacy_byok_api_key");
    const byokModelName = localStorage.getItem("pacy_byok_model_name");

    const payload: Record<string, unknown> = {
      action: "chat",
      messages: [{ role: "user", content: taskText }],
      max_iterations: 20,
      policy,
      require_approval: true,
      resume,
    };
    if (sessionId && (resume || isRunning)) {
      payload.session_id = sessionId;
    }
    if (byokBaseUrl || byokApiKey || byokModelName) {
      payload.byok = {
        base_url: byokBaseUrl || "http://localhost:8000/v1",
        api_key: byokApiKey || "EMPTY",
        model_name: byokModelName || "Qwen/Qwen2.5-Coder-32B-Instruct",
      };
    }
    return payload;
  };

  // Mid-Run Steering (server echoes steer_queued back so we avoid duplicates)
  const handleSteer = () => {
    const composed = formatPromptWithRefs(prompt, attachedRefs);
    if (!composed || !wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
    wsRef.current.send(JSON.stringify({
      action: "steer",
      content: composed,
    }));
    setPrompt("");
    setAttachedRefs([]);
  };

  // Follow-Up Queue (preserves active BYOK settings)
  const handleQueueFollowUp = () => {
    const composed = formatPromptWithRefs(prompt, attachedRefs);
    if (!composed || !wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
    wsRef.current.send(JSON.stringify(buildChatPayload(composed)));
    setPrompt("");
    setAttachedRefs([]);
  };

  const handleRunAgent = () => {
    const composed = formatPromptWithRefs(prompt, attachedRefs);
    if (!composed || !wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
    setIsRunning(true);
    setEvents((prev) =>
      resume && prev.length > 0
        ? [...prev, { type: "user_prompt", content: composed }]
        : [{ type: "user_prompt", content: composed }]
    );
    if (!resume) {
      setAnnotations([]);
    }
    setStreamText("");
    setReasoningText("");
    wsRef.current.send(JSON.stringify(buildChatPayload(composed)));
    setPrompt("");
    setAttachedRefs([]);
  };

  const captureBlockSelection = (
    targetIndex: number,
    targetKind: "assistant_message" | "tool_call_end"
  ) => {
    if (typeof window === "undefined") return;
    const raw = window.getSelection()?.toString().trim() || "";
    if (raw.length >= 2) {
      setSelectionHint({ targetIndex, targetKind, text: raw.slice(0, 600) });
    }
  };

  const openAnnotator = (
    targetIndex: number,
    targetKind: "assistant_message" | "tool_call_end",
    fallbackText: string
  ) => {
    const chosen =
      selectionHint && selectionHint.targetIndex === targetIndex
        ? selectionHint.text
        : (fallbackText || "").trim().slice(0, 220);
    setDraftAnnotation({ targetIndex, targetKind, excerpt: chosen, note: "" });
  };

  const commitAnnotation = (attachToPrompt: boolean) => {
    if (!draftAnnotation) return;
    if (!draftAnnotation.excerpt.trim() && !draftAnnotation.note.trim()) return;
    const ann: OutputAnnotation = {
      id: `ann_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
      targetIndex: draftAnnotation.targetIndex,
      targetKind: draftAnnotation.targetKind,
      excerpt: draftAnnotation.excerpt.trim(),
      note: draftAnnotation.note.trim(),
      createdAt: Date.now(),
    };
    setAnnotations((prev) => [...prev, ann]);
    if (attachToPrompt) {
      setAttachedRefs((prev) => [...prev, ann]);
    }
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({
        action: "annotate",
        id: ann.id,
        target_index: ann.targetIndex,
        target_kind: ann.targetKind,
        excerpt: ann.excerpt,
        note: ann.note,
      }));
    }
    setDraftAnnotation(null);
    setSelectionHint(null);
  };

  const attachReference = (ann: OutputAnnotation) => {
    setAttachedRefs((prev) => (prev.some((r) => r.id === ann.id) ? prev : [...prev, ann]));
  };

  const deleteAnnotation = (id: string) => {
    setAnnotations((prev) => prev.filter((a) => a.id !== id));
    setAttachedRefs((prev) => prev.filter((r) => r.id !== id));
  };

  const handleCreatePR = async () => {
    setIsCreatingPR(true);
    setPrResult(null);
    try {
      const resp = await authedFetch("/git/create-pr", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: prTitle || `TOWIU: Autonomous update on ${diffData?.branch || "main"}`,
          body: prBody || "### Autonomous Code Synthesis\nSynthesized and verified by TOWIU engineering harness.",
          branch: diffData?.branch,
          session_id: sessionId || undefined,
        }),
      });
      const data = await resp.json();
      setPrResult(data);
    } catch (err) {
      setPrResult({ status: "error", message: String(err) });
    } finally {
      setIsCreatingPR(false);
    }
  };

  const handleBrowserAction = async (action: BrowserPaneAction, extra?: Record<string, unknown>) => {
    setBrowserBusy(true);
    setBrowserError("");
    try {
      const resp = await authedFetch("/browser/action", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action,
          url: action === "navigate" ? browserUrlInput : undefined,
          session_id: sessionId || undefined,
          ...extra,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || resp.statusText);
      setBrowserState(data);
      if (data.url) setBrowserUrlInput(data.url);
    } catch (err) {
      setBrowserError(err instanceof Error ? err.message : "Browser action failed");
    } finally {
      setBrowserBusy(false);
    }
  };

  const handleRevertTurn = async (turnIndex: number) => {
    try {
      const resp = await authedFetch("/session/revert", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ turn_index: turnIndex, session_id: sessionId || undefined }),
      });
      if (!resp.ok) {
        const body = await resp.json().catch(() => ({}));
        throw new Error(body.detail || resp.statusText);
      }
      setSteerNotice(`Workspace reverted to checkpoint turn ${turnIndex}`);
      setTimeout(() => setSteerNotice(null), 4000);
      void fetchDiff();
    } catch (err) {
      setSteerNotice(`Revert failed: ${err instanceof Error ? err.message : String(err)}`);
      setTimeout(() => setSteerNotice(null), 4000);
    }
  };

  const handleDiscardFile = async (filePath: string) => {
    try {
      const resp = await authedFetch("/git/discard-file", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: filePath, session_id: sessionId || undefined }),
      });
      if (resp.ok) {
        fetchDiff();
      }
    } catch (err) {
      console.error("Failed to discard file", err);
    }
  };

  const compactionEvents = events.filter((e) => e.type === "context_compacted");
  const lastCompaction = compactionEvents[compactionEvents.length - 1];
  const mediaEvents = events.filter(
    (e) =>
      e.type === "tool_call_end" &&
      (e.tool === "generate_image" || e.tool === "generate_video" || e.tool === "read_image")
  );

  return (
    <div className="flex-1 flex flex-col min-h-[calc(100dvh-116px)] p-4 sm:p-6 gap-5 max-w-7xl mx-auto w-full">
      {/* Top Status Bar & Sessions Switcher */}
      <div className="flex flex-wrap items-center justify-between gap-4 p-4 rounded-xl bg-white/5 border border-white/10 backdrop-blur-md">
        <div className="flex items-center gap-3">
          <div className="p-2 rounded-lg bg-blue-500/10 border border-blue-500/20 text-blue-400">
            <Cpu className="w-5 h-5" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-bold text-white flex items-center gap-2">
                TOWIU Agent Orchestrator
                <span
                  className={`w-2 h-2 rounded-full ${
                    isConnected ? "bg-emerald-400 shadow-sm shadow-emerald-400" : "bg-rose-400"
                  }`}
                />
              </h2>

              {/* Session Selector Dropdown */}
              <div className="relative" ref={sessionsMenuRef}>
                <button
                  type="button"
                  aria-expanded={sessionsDropdownOpen}
                  aria-haspopup="menu"
                  onClick={() => setSessionsDropdownOpen(!sessionsDropdownOpen)}
                  className="px-2.5 py-1 rounded-md bg-white/10 hover:bg-white/15 text-white text-xs font-mono flex items-center gap-1.5 transition-all cursor-pointer"
                >
                  <span className="text-slate-400">session:</span>
                  <span className="font-semibold">{sessionId ? sessionId.slice(0, 10) : "default"}</span>
                  <ChevronDown className="w-3 h-3 text-slate-400" />
                </button>

                {sessionsDropdownOpen && (
                  <div
                    role="menu"
                    className="absolute left-0 mt-2 w-72 rounded-xl bg-[#090d1a] border border-white/15 shadow-2xl p-2 z-50 flex flex-col gap-1 max-h-80 overflow-y-auto"
                  >
                    <div className="flex items-center justify-between px-2 py-1 text-[11px] font-bold text-slate-400 uppercase">
                      <span>Active Sessions</span>
                      <div className="flex gap-1">
                        <button
                          type="button"
                          onClick={() => handleCreateSession(false)}
                          title="New Session"
                          className="px-1.5 py-0.5 rounded bg-blue-600/40 hover:bg-blue-600 text-blue-200 text-[10px] flex items-center gap-1 cursor-pointer"
                        >
                          <Plus className="w-3 h-3" /> New
                        </button>
                        <button
                          type="button"
                          onClick={() => handleCreateSession(true)}
                          title="New Isolated Git Worktree Session"
                          className="px-1.5 py-0.5 rounded bg-indigo-600/40 hover:bg-indigo-600 text-indigo-200 text-[10px] flex items-center gap-1 cursor-pointer"
                        >
                          <GitBranch className="w-3 h-3" /> Worktree
                        </button>
                      </div>
                    </div>
                    {sessionsList.map((s) => (
                      <button
                        type="button"
                        key={s.session_id}
                        onClick={() => handleSwitchSession(s.session_id)}
                        className={`p-2 rounded-lg text-left text-xs flex flex-col gap-0.5 transition-colors cursor-pointer ${
                          sessionId === s.session_id ? "bg-blue-600/30 border border-blue-500/40 text-white" : "hover:bg-white/5 text-slate-300"
                        }`}
                      >
                        <div className="flex items-center justify-between font-mono text-[11px]">
                          <span className="truncate font-semibold">{s.session_id}</span>
                          <span className={`px-1.5 py-0.2 rounded text-[9px] uppercase font-bold ${s.status === "completed" ? "bg-emerald-500/20 text-emerald-400" : "bg-blue-500/20 text-blue-400"}`}>
                            {s.status}
                          </span>
                        </div>
                        <div className="text-[11px] text-slate-400 truncate">{s.title}</div>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>
            <p className="text-xs text-slate-400">
              {isConnected ? `Connected to remote daemon (${daemonWsUrl()})` : "Daemon offline — retrying connection automatically"}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          {diffData && diffData.files.length > 0 && (
            <button
              type="button"
              onClick={() => {
                setActiveTab("review");
                void fetchDiff();
              }}
              className="px-3 py-1 rounded-md bg-amber-500/10 border border-amber-500/30 text-amber-300 flex items-center gap-1.5 hover:bg-amber-500/20 transition-all cursor-pointer"
            >
              <GitBranch className="w-3.5 h-3.5" />
              <span>{diffData.total_files} changed files</span>
            </button>
          )}
          <span className="px-3 py-1 rounded-md bg-white/5 border border-white/10 text-slate-300 font-mono text-xs">
            Engine: {customModelName || daemonModel}
          </span>
          <span
            className={`px-3 py-1 rounded-md border flex items-center gap-1.5 font-mono text-xs ${
              isConnected
                ? "bg-emerald-500/10 border-emerald-500/20 text-emerald-300"
                : "bg-rose-500/10 border-rose-500/20 text-rose-300"
            }`}
          >
            <span className={`w-1.5 h-1.5 rounded-full ${isConnected ? "bg-emerald-400 animate-pulse" : "bg-rose-400"}`} />
            {usageInfo
              ? `Ctx: ${usageInfo.utilization_pct}% (${usageInfo.prompt_tokens.toLocaleString()}/${usageInfo.context_window.toLocaleString()})${
                  usageInfo.cached_tokens > 0 ? ` · ${usageInfo.cached_tokens.toLocaleString()} cached` : ""
                }`
              : lastCompaction
              ? `Compacted: ${lastCompaction.tokens_before}→${lastCompaction.tokens_after} tok`
              : `Events: ${events.length} · Compactions: ${compactionEvents.length}`}
          </span>
          <span className="px-3 py-1 rounded-md bg-white/5 border border-white/10 text-slate-300 font-mono">
            Policy: {policy === "full_access" ? "Full Access" : "Safe Coding"}
          </span>
        </div>
      </div>

      {/* Main Console Workspace */}
      <div className="flex-1 grid grid-cols-1 lg:grid-cols-12 gap-6 min-h-0">
        {/* Left: Execution Feed / Review Pane */}
        <div className="lg:col-span-8 flex flex-col rounded-xl bg-[#03060f]/90 border border-white/10 shadow-2xl overflow-hidden">
          {/* Console Header Tabs */}
          <div className="flex items-center justify-between border-b border-white/10 px-4 py-2.5 bg-white/5">
            <div role="tablist" aria-label="Console views" className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "stream"}
                onClick={() => setActiveTab("stream")}
                className={`text-xs font-semibold px-3 py-1.5 rounded-md transition-colors cursor-pointer ${
                  activeTab === "stream" ? "bg-blue-600 text-white" : "text-slate-400 hover:text-white"
                }`}
              >
                Agent Stream
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "tools"}
                onClick={() => setActiveTab("tools")}
                className={`text-xs font-semibold px-3 py-1.5 rounded-md transition-colors cursor-pointer ${
                  activeTab === "tools" ? "bg-blue-600 text-white" : "text-slate-400 hover:text-white"
                }`}
              >
                Tool Actions
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "media"}
                onClick={() => setActiveTab("media")}
                className={`text-xs font-semibold px-3 py-1.5 rounded-md transition-colors flex items-center gap-1.5 cursor-pointer ${
                  activeTab === "media" ? "bg-blue-600 text-white" : "text-slate-400 hover:text-white"
                }`}
              >
                Media Output
                {mediaEvents.length > 0 && (
                  <span className="px-1.5 py-0.2 rounded-full bg-white/20 text-[10px]">
                    {mediaEvents.length}
                  </span>
                )}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "browser"}
                onClick={() => setActiveTab("browser")}
                className={`text-xs font-semibold px-3 py-1.5 rounded-md transition-colors flex items-center gap-1.5 cursor-pointer ${
                  activeTab === "browser" ? "bg-cyan-600 text-white" : "text-slate-400 hover:text-white"
                }`}
              >
                <Globe className="w-3.5 h-3.5" /> Browser
                {browserState?.active && (
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-300" />
                )}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "review"}
                onClick={() => {
                  setActiveTab("review");
                  void fetchDiff();
                }}
                className={`text-xs font-semibold px-3 py-1.5 rounded-md transition-colors flex items-center gap-1.5 cursor-pointer ${
                  activeTab === "review" ? "bg-indigo-600 text-white" : "text-slate-400 hover:text-white"
                }`}
              >
                <GitBranch className="w-3.5 h-3.5" /> Review / Diff
                {diffData && diffData.total_files > 0 && (
                  <span className="ml-1 px-1.5 py-0.2 rounded-full bg-white/20 text-[10px]">
                    {diffData.total_files}
                  </span>
                )}
              </button>
            </div>

            <div className="flex items-center gap-2">
              {activeTab === "review" && (
                <button
                  type="button"
                  onClick={() => fetchDiff()}
                  disabled={isLoadingDiff}
                  className="text-xs text-slate-400 hover:text-white flex items-center gap-1 cursor-pointer"
                >
                  <RefreshCw className={`w-3 h-3 ${isLoadingDiff ? "animate-spin" : ""}`} /> Refresh
                </button>
              )}
              {activeTab !== "review" && (
                <button
                  onClick={() => setEvents([])}
                  className="text-xs text-slate-400 hover:text-white flex items-center gap-1 cursor-pointer"
                >
                  <RefreshCw className="w-3 h-3" /> Clear
                </button>
              )}
            </div>
          </div>

          {/* Steer notification alert */}
          {steerNotice && (
            <div className="mx-4 mt-3 p-2.5 rounded-lg bg-purple-950/70 border border-purple-500/40 text-purple-200 text-xs flex items-center gap-2 animate-fade-in">
              <Compass className="w-4 h-4 text-purple-400 animate-spin" />
              <span><strong>Operator Steer Applied:</strong> {steerNotice}</span>
            </div>
          )}

          {/* Main Tab Body */}
          {activeTab === "review" ? (
            <ReviewDiffPanel
              diffData={diffData}
              isLoadingDiff={isLoadingDiff}
              selectedFile={selectedFile}
              setSelectedFile={setSelectedFile}
              prModalOpen={prModalOpen}
              setPrModalOpen={setPrModalOpen}
              prTitle={prTitle}
              setPrTitle={setPrTitle}
              prBody={prBody}
              setPrBody={setPrBody}
              isCreatingPR={isCreatingPR}
              prResult={prResult}
              onCreatePR={handleCreatePR}
              onDiscardFile={handleDiscardFile}
            />
          ) : activeTab === "tools" ? (
            /* Tool Actions Tab */
            <div ref={scrollRef} className="flex-1 p-4 overflow-y-auto font-mono text-xs space-y-3">
              {events.filter((e) => e.type.startsWith("tool_call")).length === 0 ? (
                <div className="h-full flex flex-col items-center justify-center text-slate-500 space-y-2">
                  <Wrench className="w-8 h-8 opacity-40" />
                  <p>No tool executions in this turn yet.</p>
                </div>
              ) : (
                events.map((ev, idx) => {
                  if (ev.type === "tool_call_start") {
                    return (
                      <div key={idx} className="p-2.5 rounded-lg bg-amber-500/10 border border-amber-500/20 text-amber-300">
                        <span className="font-bold">[Tool Call]</span> {ev.tool}({JSON.stringify(ev.arguments)})
                      </div>
                    );
                  }
                  if (ev.type === "tool_call_end") {
                    return (
                      <div key={idx} className="p-2.5 rounded-lg bg-emerald-500/10 border border-emerald-500/20 text-emerald-300 whitespace-pre-wrap">
                        <span className="font-bold">[Tool Result]</span> {ev.output}
                      </div>
                    );
                  }
                  return null;
                })
              )}
            </div>
          ) : activeTab === "browser" ? (
            <LiveBrowserPane
              browserState={browserState}
              browserUrlInput={browserUrlInput}
              setBrowserUrlInput={setBrowserUrlInput}
              browserMode={browserMode}
              setBrowserMode={setBrowserMode}
              browserBusy={browserBusy}
              browserError={browserError}
              onAction={(action, extra) => void handleBrowserAction(action, extra)}
            />
          ) : activeTab === "media" ? (
            /* Media Output Tab */
            <div className="flex-1 p-4 overflow-y-auto">
              {mediaEvents.length === 0 ? (
                <div className="h-full flex flex-col items-center justify-center text-slate-500 space-y-3 p-6">
                  <ImageIcon className="w-12 h-12 opacity-40 text-pink-400" />
                  <p className="text-sm font-semibold text-slate-300">Multi-Modal Canvas</p>
                  <p className="text-xs text-slate-500 max-w-sm text-center">
                    Generated image diagrams, vision reads, and diffusion video outputs will appear here when the agent calls media tools.
                  </p>
                </div>
              ) : (
                <div className="space-y-3">
                  {mediaEvents.map((ev, idx) => (
                    <div
                      key={idx}
                      className="p-3.5 rounded-xl bg-white/5 border border-white/10 text-xs space-y-1.5"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-mono font-bold text-pink-300">{ev.tool}</span>
                        <span
                          className={`px-2 py-0.5 rounded text-[10px] font-bold border ${
                            ev.success !== false
                              ? "bg-emerald-500/10 border-emerald-500/20 text-emerald-400"
                              : "bg-rose-500/10 border-rose-500/20 text-rose-400"
                          }`}
                        >
                          {ev.success !== false ? "READY" : "FAILED"}
                        </span>
                      </div>
                      <p className="font-mono text-slate-300 whitespace-pre-wrap break-all">
                        {ev.output}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ) : (
            /* Default: Agent Stream Tab */
            <div ref={scrollRef} className="flex-1 p-4 overflow-y-auto font-mono text-xs space-y-3">
              {events.length === 0 && !streamText && !reasoningText ? (
                <div className="h-full flex flex-col items-center justify-center text-slate-500 space-y-2">
                  <Terminal className="w-8 h-8 opacity-40" />
                  <p>Harness ready. Enter a task below to start the autonomous agent loop.</p>
                </div>
              ) : (
                <>
                  {events.map((ev, idx) => {
                    if (ev.type === "user_prompt") {
                      const prevTurnStart = events
                        .slice(0, idx)
                        .reverse()
                        .find((e) => e.type === "turn_start" && typeof e.checkpoint_turn === "number");
                      return (
                        <div key={idx} className="p-3 rounded-lg bg-blue-900/20 border border-blue-500/20 text-blue-200 flex items-start justify-between gap-2">
                          <div>
                            <span className="font-bold text-blue-400">&gt; User Task:</span> {ev.content}
                          </div>
                          <div className="flex items-center gap-1 shrink-0">
                            {prevTurnStart && typeof prevTurnStart.checkpoint_turn === "number" && (
                              <button
                                type="button"
                                onClick={() => void handleRevertTurn(prevTurnStart.checkpoint_turn!)}
                                title="Restore workspace files to before this turn"
                                className="px-2 py-1 rounded bg-white/5 hover:bg-amber-500/20 text-slate-400 hover:text-amber-300 text-[10px] flex items-center gap-1 transition-colors cursor-pointer"
                              >
                                <RotateCcw className="w-3 h-3" /> Revert
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => handleForkSession(idx)}
                              title="Fork session from this point"
                              className="px-2 py-1 rounded bg-white/5 hover:bg-white/10 text-slate-400 hover:text-white text-[10px] flex items-center gap-1 transition-colors cursor-pointer"
                            >
                              <GitFork className="w-3 h-3" /> Fork
                            </button>
                          </div>
                        </div>
                      );
                    }
                    if (ev.type === "subagent_start") {
                      return (
                        <div key={idx} className="p-2.5 rounded-lg bg-cyan-950/40 border border-cyan-500/30 text-cyan-200 flex items-center gap-2">
                          <Bot className="w-4 h-4 text-cyan-400 shrink-0" />
                          <span><strong>[Subagent Spawned · {ev.role}]:</strong> {ev.task}</span>
                        </div>
                      );
                    }
                    if (ev.type === "subagent_end") {
                      return (
                        <div key={idx} className="p-2.5 rounded-lg bg-cyan-900/20 border border-cyan-500/20 text-cyan-300">
                          <span className="font-bold">[Subagent Report · {ev.role}]:</span> {ev.summary}
                        </div>
                      );
                    }
                    if (ev.type === "steer_queued") {
                      return (
                        <div key={idx} className="p-2.5 rounded-lg bg-purple-900/30 border border-purple-500/30 text-purple-300 flex items-center gap-2">
                          <Compass className="w-4 h-4 text-purple-400 shrink-0" />
                          <span><strong>[Mid-Flight Steer Queued]:</strong> {ev.content}</span>
                        </div>
                      );
                    }
                    if (ev.type === "steer_injected") {
                      return (
                        <div key={idx} className="p-2.5 rounded-lg bg-purple-950/50 border border-purple-400/40 text-purple-200 flex items-center gap-2">
                          <Compass className="w-4 h-4 text-purple-400 animate-spin shrink-0" />
                          <span><strong>[Steer Applied to Agent Loop]:</strong> Injected into active turn</span>
                        </div>
                      );
                    }
                    if (ev.type === "follow_up_queued") {
                      return (
                        <div key={idx} className="p-2.5 rounded-lg bg-blue-900/25 border border-blue-500/30 text-blue-300 flex items-center gap-2">
                          <ListPlus className="w-4 h-4 text-blue-400 shrink-0" />
                          <span><strong>[Follow-Up Queued #{ev.queue_length}]:</strong> {ev.prompt}</span>
                        </div>
                      );
                    }
                    if (ev.type === "follow_up_started") {
                      return (
                        <div key={idx} className="p-2.5 rounded-lg bg-blue-950/40 border border-blue-400/40 text-blue-200 flex items-center gap-2">
                          <Play className="w-4 h-4 text-blue-400 fill-current shrink-0" />
                          <span><strong>[Follow-Up Turn Started]:</strong> Drained from queue ({ev.remaining_queue} remaining)</span>
                        </div>
                      );
                    }
                    if (ev.type === "assistant_message") {
                      const blockAnns = annotations.filter((a) => a.targetIndex === idx);
                      const hasSelection = selectionHint && selectionHint.targetIndex === idx;
                      return (
                        <div
                          key={idx}
                          onMouseUp={() => captureBlockSelection(idx, "assistant_message")}
                          onKeyUp={() => captureBlockSelection(idx, "assistant_message")}
                          className="p-3 rounded-lg bg-white/5 border border-white/5 text-slate-200 whitespace-pre-wrap flex flex-col gap-2"
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0 flex-1 space-y-2">
                              {ev.reasoning && (
                                <details className="rounded-md bg-slate-900/70 border border-slate-700/50 px-2.5 py-1.5 text-[11px] text-slate-400">
                                  <summary className="cursor-pointer font-semibold text-slate-300 select-none">
                                    Reasoning Trace
                                  </summary>
                                  <div className="mt-1.5 whitespace-pre-wrap text-slate-400">{ev.reasoning}</div>
                                </details>
                              )}
                              {ev.content && (
                                <div className="select-text">
                                  <span className="font-bold text-violet-400">Agent #{idx + 1}:</span> {ev.content}
                                </div>
                              )}
                            </div>
                            <div className="flex items-center gap-1 shrink-0">
                              <button
                                type="button"
                                onClick={() => openAnnotator(idx, "assistant_message", ev.content || ev.reasoning || "")}
                                title="Annotate or reference part of this response"
                                className="px-2 py-1 rounded bg-white/5 hover:bg-cyan-500/20 text-slate-400 hover:text-cyan-300 text-[10px] flex items-center gap-1 transition-colors cursor-pointer"
                              >
                                <MessageSquarePlus className="w-3 h-3" /> Annotate
                              </button>
                              <button
                                type="button"
                                onClick={() => handleForkSession(idx)}
                                title="Fork session from this point"
                                className="px-2 py-1 rounded bg-white/5 hover:bg-white/10 text-slate-400 hover:text-white text-[10px] flex items-center gap-1 transition-colors cursor-pointer"
                              >
                                <GitFork className="w-3 h-3" /> Fork
                              </button>
                            </div>
                          </div>

                          {hasSelection && !draftAnnotation && (
                            <div className="flex items-center justify-between px-2.5 py-1.5 rounded bg-cyan-950/60 border border-cyan-500/40 text-[11px]">
                              <span className="text-cyan-200 truncate mr-2 font-mono">
                                Selected: &ldquo;{selectionHint.text}&rdquo;
                              </span>
                              <button
                                type="button"
                                onClick={() => openAnnotator(idx, "assistant_message", selectionHint.text)}
                                className="px-2 py-0.5 rounded bg-cyan-600 hover:bg-cyan-500 text-white font-semibold shrink-0 cursor-pointer"
                              >
                                Quote & Annotate
                              </button>
                            </div>
                          )}

                          <PinnedAnnotationsList
                            annotations={blockAnns}
                            onAttachRef={attachReference}
                            onDelete={deleteAnnotation}
                          />

                          {draftAnnotation && draftAnnotation.targetIndex === idx && (
                            <AnnotationComposer
                              excerpt={draftAnnotation.excerpt}
                              note={draftAnnotation.note}
                              onChangeExcerpt={(excerpt) =>
                                setDraftAnnotation((prev) => (prev ? { ...prev, excerpt } : prev))
                              }
                              onChangeNote={(note) =>
                                setDraftAnnotation((prev) => (prev ? { ...prev, note } : prev))
                              }
                              onPinAndReference={() => commitAnnotation(true)}
                              onPinOnly={() => commitAnnotation(false)}
                              onCancel={() => {
                                setDraftAnnotation(null);
                                setSelectionHint(null);
                              }}
                            />
                          )}
                        </div>
                      );
                    }
                    if (ev.type === "tool_call_start") {
                      return (
                        <div key={idx} className="p-2.5 rounded-lg bg-amber-500/10 border border-amber-500/20 text-amber-300">
                          <span className="font-bold">[Tool Call]</span> {ev.tool}({JSON.stringify(ev.arguments)})
                        </div>
                      );
                    }
                    if (ev.type === "tool_call_end") {
                      const blockAnns = annotations.filter((a) => a.targetIndex === idx);
                      const hasSelection = selectionHint && selectionHint.targetIndex === idx;
                      return (
                        <div
                          key={idx}
                          onMouseUp={() => captureBlockSelection(idx, "tool_call_end")}
                          onKeyUp={() => captureBlockSelection(idx, "tool_call_end")}
                          className="p-2.5 rounded-lg bg-emerald-500/10 border border-emerald-500/20 text-emerald-300 whitespace-pre-wrap space-y-2"
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0 flex-1 select-text">
                              <span className="font-bold">[Tool Result #{idx + 1}]</span> {ev.output}
                            </div>
                            <button
                              type="button"
                              onClick={() => openAnnotator(idx, "tool_call_end", ev.output || "")}
                              title="Annotate or reference this tool output"
                              className="px-2 py-0.5 rounded bg-white/5 hover:bg-cyan-500/20 text-emerald-200 hover:text-cyan-200 text-[10px] flex items-center gap-1 shrink-0 cursor-pointer"
                            >
                              <MessageSquarePlus className="w-3 h-3" /> Annotate
                            </button>
                          </div>

                          {hasSelection && !draftAnnotation && (
                            <div className="flex items-center justify-between px-2.5 py-1.5 rounded bg-cyan-950/60 border border-cyan-500/40 text-[11px]">
                              <span className="text-cyan-200 truncate mr-2 font-mono">
                                Selected: &ldquo;{selectionHint.text}&rdquo;
                              </span>
                              <button
                                type="button"
                                onClick={() => openAnnotator(idx, "tool_call_end", selectionHint.text)}
                                className="px-2 py-0.5 rounded bg-cyan-600 hover:bg-cyan-500 text-white font-semibold shrink-0 cursor-pointer"
                              >
                                Quote & Annotate
                              </button>
                            </div>
                          )}

                          <PinnedAnnotationsList
                            annotations={blockAnns}
                            onAttachRef={attachReference}
                            onDelete={deleteAnnotation}
                          />

                          {draftAnnotation && draftAnnotation.targetIndex === idx && (
                            <AnnotationComposer
                              excerpt={draftAnnotation.excerpt}
                              note={draftAnnotation.note}
                              onChangeExcerpt={(excerpt) =>
                                setDraftAnnotation((prev) => (prev ? { ...prev, excerpt } : prev))
                              }
                              onChangeNote={(note) =>
                                setDraftAnnotation((prev) => (prev ? { ...prev, note } : prev))
                              }
                              onPinAndReference={() => commitAnnotation(true)}
                              onPinOnly={() => commitAnnotation(false)}
                              onCancel={() => {
                                setDraftAnnotation(null);
                                setSelectionHint(null);
                              }}
                            />
                          )}
                        </div>
                      );
                    }
                    if (ev.type === "impact_notice" && ev.impact && ev.impact.level !== "low" && ev.impact.level !== "none") {
                      return (
                        <div key={idx} className={`p-2 rounded-lg border ${impactStyle(ev.impact.level).box}`}>
                          <span className={`text-[10px] font-bold uppercase ${impactStyle(ev.impact.level).text}`}>
                            impact · {ev.impact.level}
                          </span>
                          <span className="text-[11px] text-slate-400 ml-2">{ev.impact.reasons.join(" · ")}</span>
                        </div>
                      );
                    }
                    if (ev.type === "context_compacted") {
                      return (
                        <div key={idx} className="p-2 rounded-lg bg-slate-800/60 border border-slate-600/40 text-slate-400">
                          [Context Compactor] compacted {ev.tokens_before} → {ev.tokens_after} tokens
                        </div>
                      );
                    }
                    if (ev.type === "error") {
                      return (
                        <div key={idx} className="p-2.5 rounded-lg bg-rose-900/20 border border-rose-500/30 text-rose-300">
                          <AlertCircle className="w-4 h-4 inline mr-1" /> {ev.message}
                        </div>
                      );
                    }
                    if (ev.type === "complete") {
                      return (
                        <div key={idx} className="p-2.5 rounded-lg bg-emerald-900/20 border border-emerald-500/30 text-emerald-400 flex items-center gap-2">
                          <CheckCircle className="w-4 h-4" /> Agent execution successfully completed.
                        </div>
                      );
                    }
                    return null;
                  })}
                  {reasoningText && (
                    <div className="p-3 rounded-lg bg-slate-900/60 border border-slate-700/50 text-slate-400 whitespace-pre-wrap text-[11px]">
                      <span className="font-bold text-slate-300">Thinking:</span> {reasoningText}
                      <span className="animate-pulse">▍</span>
                    </div>
                  )}
                  {streamText && (
                    <div className="p-3 rounded-lg bg-white/5 border border-violet-500/20 text-slate-200 whitespace-pre-wrap">
                      <span className="font-bold text-violet-400">Agent:</span> {streamText}
                      <span className="animate-pulse">▍</span>
                    </div>
                  )}
                </>
              )}
            </div>
          )}

          {/* Approval Gate */}
          {pendingApproval && (
            <ApprovalGate pendingApproval={pendingApproval} onRespond={respondApproval} />
          )}

          {/* Prompt Input Box & Operator Steering/Queue Controls */}
          <div className="p-3 border-t border-white/10 bg-white/5 flex flex-col gap-2">
            {/* Attached AI output reference chips */}
            <AttachedReferencesTray
              refs={attachedRefs}
              onRemove={(id) => setAttachedRefs((prev) => prev.filter((r) => r.id !== id))}
              onClear={() => setAttachedRefs([])}
            />
            {/* Follow-up queue indicator pill tray */}
            {followUpQueue.length > 0 && (
              <div className="flex items-center gap-2 px-3 py-1.5 rounded-lg bg-blue-950/40 border border-blue-500/30 text-xs text-blue-300">
                <ListPlus className="w-4 h-4 text-blue-400 shrink-0" />
                <span className="font-semibold">Follow-Up Queue ({followUpQueue.length}):</span>
                <div className="flex gap-2 overflow-x-auto">
                  {followUpQueue.map((item, i) => (
                    <span key={i} className="px-2 py-0.5 rounded bg-white/10 text-white font-mono text-[11px] truncate max-w-[200px]">
                      #{i + 1}: {item}
                    </span>
                  ))}
                </div>
              </div>
            )}

            <div className="flex items-center justify-between text-xs text-slate-400">
              <div className="flex items-center gap-3">
                <label className="flex items-center gap-1.5">
                  Policy:
                  <select
                    value={policy}
                    onChange={(e) => setPolicy(e.target.value as "safe_coding" | "full_access")}
                    disabled={isRunning}
                    className="px-2 py-1 rounded-md bg-black/60 border border-white/10 text-white"
                  >
                    <option value="full_access">Full Access (approval-gated shell)</option>
                    <option value="safe_coding">Safe Coding (no shell)</option>
                  </select>
                </label>
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={resume}
                    disabled={isRunning || !sessionId}
                    onChange={(e) => setResume(e.target.checked)}
                    className="accent-blue-500"
                  />
                  Resume session{sessionId ? ` (${sessionId})` : ""}
                </label>
              </div>

              {/* Keyboard shortcuts hint */}
              <div className="text-[11px] text-slate-500 hidden sm:block">
                {isRunning ? (
                  <span>
                    <kbd className="px-1.5 py-0.5 bg-white/10 rounded text-slate-300 font-mono">⌘↵</kbd> Steer · <kbd className="px-1.5 py-0.5 bg-white/10 rounded text-slate-300 font-mono">↵</kbd> Queue follow-up
                  </span>
                ) : (
                  <span>
                    <kbd className="px-1.5 py-0.5 bg-white/10 rounded text-slate-300 font-mono">↵</kbd> Execute
                  </span>
                )}
              </div>
            </div>

            <div className="flex gap-2">
              <input
                type="text"
                placeholder={
                  isRunning
                    ? "Agent active... Steer mid-flight (⌘↵) or queue follow-up (↵)..."
                    : "Give the agent a task (e.g. 'Refactor the database queries and write unit tests')..."
                }
                value={prompt}
                disabled={!isConnected}
                onChange={(e) => setPrompt(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    if (e.metaKey || e.ctrlKey) {
                      e.preventDefault();
                      if (isRunning) {
                        handleSteer();
                      } else {
                        handleRunAgent();
                      }
                    } else {
                      e.preventDefault();
                      if (isRunning) {
                        handleQueueFollowUp();
                      } else {
                        handleRunAgent();
                      }
                    }
                  }
                }}
                className="flex-1 px-4 py-2.5 rounded-lg bg-black/60 border border-white/10 text-white text-sm focus:outline-none focus:border-blue-500 disabled:opacity-50"
              />

              {/* Voice Speech-to-Text Button */}
              <button
                type="button"
                onClick={toggleVoiceRecognition}
                title={isListening ? "Listening... Click to stop" : "Voice input (hold or click to dictate)"}
                className={`px-3 py-2.5 rounded-lg border transition-all cursor-pointer ${
                  isListening
                    ? "bg-rose-500/20 border-rose-500/50 text-rose-300 animate-pulse"
                    : "bg-white/5 border-white/10 text-slate-400 hover:text-white"
                }`}
              >
                {isListening ? <MicOff className="w-4 h-4" /> : <Mic className="w-4 h-4" />}
              </button>

              {isRunning ? (
                /* Dual Action Buttons when Agent is Running: Steer + Queue */
                <>
                  <button
                    onClick={handleSteer}
                    disabled={!isConnected || (!prompt.trim() && attachedRefs.length === 0)}
                    title="Inject directive mid-flight into current loop (Cmd+Enter / Ctrl+Enter)"
                    className="px-3 py-2.5 rounded-lg bg-gradient-to-r from-purple-600 to-indigo-600 hover:from-purple-500 hover:to-indigo-500 text-white text-xs font-semibold flex items-center gap-1.5 shadow-md disabled:opacity-50 transition-all cursor-pointer"
                  >
                    <Compass className="w-4 h-4" /> Steer
                  </button>
                  <button
                    onClick={handleQueueFollowUp}
                    disabled={!isConnected || (!prompt.trim() && attachedRefs.length === 0)}
                    title="Queue follow-up task to execute next (Enter)"
                    className="px-3 py-2.5 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-xs font-semibold flex items-center gap-1.5 shadow-md disabled:opacity-50 transition-all cursor-pointer"
                  >
                    <ListPlus className="w-4 h-4" /> Queue
                  </button>
                  <button
                    onClick={handleCancel}
                    title="Abort current execution"
                    className="px-3 py-2.5 rounded-lg bg-rose-600 hover:bg-rose-500 text-white text-xs font-semibold shadow-md transition-all cursor-pointer flex items-center gap-1"
                  >
                    <Square className="w-3.5 h-3.5 fill-current" /> Stop
                  </button>
                </>
              ) : (
                /* Single Action Button when Idle: Execute */
                <button
                  onClick={handleRunAgent}
                  disabled={!isConnected || (!prompt.trim() && attachedRefs.length === 0)}
                  className="px-5 py-2.5 rounded-lg bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-500 hover:to-indigo-500 text-white text-sm font-semibold flex items-center gap-2 shadow-md disabled:opacity-50 transition-all cursor-pointer"
                >
                  <Play className="w-4 h-4 fill-current" /> Execute
                </button>
              )}
            </div>
          </div>
        </div>

        {/* Right: Quick Tools & Capability Panel */}
        <div className="lg:col-span-4 flex flex-col gap-4">
          <div className="p-5 rounded-xl bg-white/5 border border-white/10 backdrop-blur-md">
            <h3 className="text-sm font-bold text-white mb-3 flex items-center gap-2">
              <Layers className="w-4 h-4 text-blue-400" /> Multi-Modal Dispatcher
            </h3>
            <p className="text-xs text-slate-400 mb-4">
              Agent has direct tool capabilities to write code, patch files, run bash/powershell, and call image/video diffusion pipelines.
            </p>

            <div className="space-y-2 text-xs">
              <div className="p-2.5 rounded-lg bg-black/40 border border-white/5 flex items-center justify-between">
                <span className="text-slate-300 flex items-center gap-2">
                  <Terminal className="w-3.5 h-3.5 text-blue-400" /> CLI Sandbox
                </span>
                <span className={`font-semibold ${
                  !isConnected ? "text-slate-500" : policy === "full_access" ? "text-emerald-400" : "text-amber-300"
                }`}>
                  {!isConnected ? "Offline" : policy === "full_access" ? "Active (Approval-Gated)" : "Blocked (Safe Mode)"}
                </span>
              </div>
              <div className="p-2.5 rounded-lg bg-black/40 border border-white/5 flex items-center justify-between">
                <span className="text-slate-300 flex items-center gap-2">
                  <Folder className="w-3.5 h-3.5 text-indigo-400" /> Workspace Patching
                </span>
                <span className={`font-semibold ${isConnected ? "text-emerald-400" : "text-slate-500"}`}>
                  {isConnected ? "Ready" : "Offline"}
                </span>
              </div>
              <div className="p-2.5 rounded-lg bg-black/40 border border-white/5 flex items-center justify-between">
                <span className="text-slate-300 flex items-center gap-2">
                  <ImageIcon className="w-3.5 h-3.5 text-pink-400" /> Image Synthesis
                </span>
                <span className="text-slate-400">
                  {mediaEvents.some((e) => e.tool === "generate_image") ? "Active" : "Endpoint Ready"}
                </span>
              </div>
              <div className="p-2.5 rounded-lg bg-black/40 border border-white/5 flex items-center justify-between">
                <span className="text-slate-300 flex items-center gap-2">
                  <Globe className="w-3.5 h-3.5 text-cyan-400" /> In-Harness Browser
                </span>
                <span className={`font-semibold ${browserState?.active ? "text-emerald-400" : "text-slate-400"}`}>
                  {browserState?.active ? "Active" : "Standby"}
                </span>
              </div>
              <div className="p-2.5 rounded-lg bg-black/40 border border-white/5 flex items-center justify-between">
                <span className="text-slate-300 flex items-center gap-2">
                  <Layers className="w-3.5 h-3.5 text-violet-400" /> MCP Servers
                </span>
                <span className="text-slate-300 font-mono">
                  {mcpCount > 0 ? `${mcpCount} connected` : "None (.mcp.json)"}
                </span>
              </div>
              <div className="p-2.5 rounded-lg bg-black/40 border border-white/5 flex items-center justify-between">
                <span className="text-slate-300 flex items-center gap-2">
                  <Video className="w-3.5 h-3.5 text-purple-400" /> Video Synthesis
                </span>
                <span className="text-slate-400">
                  {mediaEvents.some((e) => e.tool === "generate_video") ? "Active" : "Endpoint Ready"}
                </span>
              </div>
            </div>
          </div>

          <div className="flex-1 p-5 rounded-xl bg-white/5 border border-white/10 backdrop-blur-md flex flex-col justify-between">
            <div>
              <h3 className="text-sm font-bold text-white mb-2 flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-violet-400" /> SWE-bench &amp; Evals Mode
              </h3>
              <p className="text-xs text-slate-400 leading-relaxed">
                Run standard issue solving tests against your self-hosted open-weights instances to score coding precision and autonomous problem resolution.
              </p>
            </div>

            <div className="mt-4 pt-4 border-t border-white/10">
              <Link
                href="/evals"
                className="w-full py-2 px-3 rounded-lg bg-white/10 hover:bg-white/15 text-white text-xs font-semibold flex items-center justify-center gap-2 transition-all"
              >
                Open Evaluation Center
              </Link>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
