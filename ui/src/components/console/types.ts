export interface BrowserConsoleEntry {
  level: string;
  text: string;
}

export interface BrowserNetworkError {
  url: string;
  status: number;
  method: string;
}

export interface BrowserState {
  active: boolean;
  url: string;
  title: string;
  screenshot_b64: string;
  console_logs: BrowserConsoleEntry[];
  network_errors: BrowserNetworkError[];
}

export interface UsageInfo {
  prompt_tokens: number;
  completion_tokens: number;
  cached_tokens: number;
  context_window: number;
  utilization_pct: number;
}

export interface OutputAnnotation {
  id: string;
  targetIndex: number;
  targetKind: "assistant_message" | "tool_call_end";
  excerpt: string;
  note: string;
  createdAt: number;
}

export interface AgentEvent {
  type: string;
  id?: string;
  iteration?: number;
  content?: string;
  reasoning?: string;
  tool?: string;
  target_index?: number;
  target_kind?: "assistant_message" | "tool_call_end";
  excerpt?: string;
  note?: string;
  arguments?: Record<string, unknown>;
  output?: string;
  success?: boolean;
  message?: string;
  call_id?: string;
  session_id?: string;
  resumed?: boolean;
  tokens_before?: number;
  tokens_after?: number;
  queue_length?: number;
  remaining_queue?: number;
  prompt?: string;
  events?: AgentEvent[];
  checkpoint_turn?: number;
  role?: string;
  task?: string;
  summary?: string;
  state?: BrowserState;
  prompt_tokens?: number;
  completion_tokens?: number;
  cached_tokens?: number;
  context_window?: number;
  utilization_pct?: number;
  impact?: {
    level: string;
    reasons: string[];
    categories: string[];
  };
  reason?: string;
}

export interface SessionItem {
  session_id: string;
  created_at: number;
  title: string;
  event_count: number;
  status: string;
}

export interface GitFileStatus {
  path: string;
  status: string;
}

export interface GitDiffData {
  status: string;
  diff: string;
  files: GitFileStatus[];
  branch: string;
  total_files: number;
  message?: string;
}
