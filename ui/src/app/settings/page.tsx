"use client";

import { useState, useEffect } from "react";
import { Key, Server, Save, CheckCircle, Sparkles, Loader2, AlertCircle } from "lucide-react";
import { authedFetch } from "@/lib/daemon";
import { storeSharedToken } from "@/lib/auth";

interface ModelPreset {
  id: string;
  name: string;
  provider: string;
  category:
    | "Ultra-Fast Silicon & LPUs"
    | "Frontier Open-Weights"
    | "Specialized Reasoning & SWE"
    | "Cloud Inference Engines";
  baseUrl: string;
  defaultModel: string;
  keyPlaceholder: string;
  speed: string;
  description: string;
}

const PRESETS: ModelPreset[] = [
  {
    id: "cerebras",
    name: "Cerebras Inference (Wafer-Scale)",
    provider: "Cerebras Systems",
    category: "Ultra-Fast Silicon & LPUs",
    baseUrl: "https://api.cerebras.ai/v1",
    defaultModel: "deepseek-r1-distill-llama-70b",
    keyPlaceholder: "csk-...",
    speed: "1,800+ tok/s",
    description:
      "Wafer-Scale Engine (WSE-3) inference for near-instant multi-turn tool calling.",
  },
  {
    id: "groq",
    name: "Groq LPU Engine",
    provider: "Groq",
    category: "Ultra-Fast Silicon & LPUs",
    baseUrl: "https://api.groq.com/openai/v1",
    defaultModel: "deepseek-r1-distill-llama-70b",
    keyPlaceholder: "gsk_...",
    speed: "750+ tok/s",
    description: "Language Processing Unit (LPU) architecture delivering ultra-low TTFT.",
  },
  {
    id: "deepseek-r1",
    name: "DeepSeek R1 / V4 Flash",
    provider: "DeepSeek AI",
    category: "Frontier Open-Weights",
    baseUrl: "https://api.deepseek.com/v1",
    defaultModel: "deepseek-reasoner",
    keyPlaceholder: "sk-...",
    speed: "Reasoning Heavy",
    description:
      "Frontier chain-of-thought open reasoning architecture for SWE-bench and mathematical synthesis.",
  },
  {
    id: "qwen-max-coder",
    name: "Qwen 2.5 Coder 32B / 72B",
    provider: "Alibaba Cloud / ModelScope",
    category: "Frontier Open-Weights",
    baseUrl: "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
    defaultModel: "qwen2.5-coder-32b-instruct",
    keyPlaceholder: "sk-...",
    speed: "High Throughput",
    description:
      "Open weights tuned for AST code repair, repository navigation, and multi-file unified diff patching.",
  },
  {
    id: "mistral-large-4",
    name: "Mistral Large 4 / Pixtral",
    provider: "Mistral AI",
    category: "Frontier Open-Weights",
    baseUrl: "https://api.mistral.ai/v1",
    defaultModel: "mistral-large-latest",
    keyPlaceholder: "mis_...",
    speed: "Fast MoE",
    description:
      "Flagship mixture-of-experts model optimized for function calling and enterprise code.",
  },
  {
    id: "zai-glm",
    name: "Z.AI (Zhipu AI GLM-4 / Zero)",
    provider: "Z.AI / Zhipu",
    category: "Frontier Open-Weights",
    baseUrl: "https://open.bigmodel.cn/api/paas/v4",
    defaultModel: "glm-4-plus",
    keyPlaceholder: "z-ai-key...",
    speed: "Fast Frontier",
    description: "GLM-4 Plus and GLM coding reasoning models with large context windows.",
  },
  {
    id: "fireworks-ai",
    name: "Fireworks AI Fast Engine",
    provider: "Fireworks AI",
    category: "Cloud Inference Engines",
    baseUrl: "https://api.fireworks.ai/inference/v1",
    defaultModel: "accounts/fireworks/models/deepseek-r1",
    keyPlaceholder: "fw_...",
    speed: "Optimized MoE",
    description: "Production compound inference with speculative decoding and prefix caching.",
  },
  {
    id: "hyperbolic",
    name: "Hyperbolic Decentralized Cloud",
    provider: "Hyperbolic AI",
    category: "Cloud Inference Engines",
    baseUrl: "https://api.hyperbolic.xyz/v1",
    defaultModel: "deepseek-ai/DeepSeek-R1",
    keyPlaceholder: "hyp_...",
    speed: "Low Latency",
    description: "Decentralized GPU cluster offering open-weights access at competitive pricing.",
  },
  {
    id: "together-turbo",
    name: "Together AI Turbo",
    provider: "Together AI",
    category: "Cloud Inference Engines",
    baseUrl: "https://api.together.xyz/v1",
    defaultModel: "deepseek-ai/DeepSeek-R1",
    keyPlaceholder: "tog_...",
    speed: "High Speed",
    description: "Serverless open-weights cloud supporting 128k+ contexts.",
  },
  {
    id: "runpod-vllm",
    name: "RunPod Dedicated Cloud Node",
    provider: "RunPod GPU Cloud",
    category: "Specialized Reasoning & SWE",
    baseUrl: "http://your-runpod-ip:8000/v1",
    defaultModel: "deepseek-ai/DeepSeek-R1-Distill-Qwen-32B",
    keyPlaceholder: "EMPTY (or pod secret)",
    speed: "Bare-Metal H100/H200",
    description: "Private vLLM / SGLang deployment on dedicated H100/Blackwell instances.",
  },
  {
    id: "lambda-cloud",
    name: "Lambda Labs Compute Node",
    provider: "Lambda Labs",
    category: "Specialized Reasoning & SWE",
    baseUrl: "http://your-lambda-ip:8000/v1",
    defaultModel: "Qwen/Qwen2.5-Coder-32B-Instruct",
    keyPlaceholder: "EMPTY",
    speed: "Dedicated Tensor Cores",
    description: "Self-hosted private inference instance deployed on NVIDIA GPU clusters.",
  },
];

const CATEGORIES = [
  "All",
  "Ultra-Fast Silicon & LPUs",
  "Frontier Open-Weights",
  "Cloud Inference Engines",
  "Specialized Reasoning & SWE",
];

function normalizePolicy(raw: string | null): "full_access" | "safe_coding" | "read_only" {
  if (raw === "safe" || raw === "safe_coding") return "safe_coding";
  if (raw === "readonly" || raw === "read_only") return "read_only";
  return "full_access";
}

export default function SettingsPage() {
  const [baseUrl, setBaseUrl] = useState("http://localhost:8000/v1");
  const [apiKey, setApiKey] = useState("");
  const [modelName, setModelName] = useState("deepseek-ai/DeepSeek-R1");
  const [accessPolicy, setAccessPolicy] = useState<"full_access" | "safe_coding" | "read_only">("full_access");
  const [activeCategory, setActiveCategory] = useState<string>("All");
  const [saveMessage, setSaveMessage] = useState<{ type: "ok" | "warn"; text: string } | null>(null);
  const [daemonToken, setDaemonToken] = useState("");
  const [tokenSaved, setTokenSaved] = useState(false);

  const [discovering, setDiscovering] = useState(false);
  const [discoveredModels, setDiscoveredModels] = useState<string[]>([]);
  const [discoverError, setDiscoverError] = useState("");

  useEffect(() => {
    let active = true;
    (async () => {
      await Promise.resolve();
      if (!active) return;
      const localBaseUrl = localStorage.getItem("pacy_byok_base_url");
      const localApiKey = localStorage.getItem("pacy_byok_api_key");
      const localModelName = localStorage.getItem("pacy_byok_model_name");
      const localPolicy = localStorage.getItem("pacy_access_policy");

      if (localBaseUrl) setBaseUrl(localBaseUrl);
      if (localApiKey) setApiKey(localApiKey);
      if (localModelName) setModelName(localModelName);
      if (localPolicy) setAccessPolicy(normalizePolicy(localPolicy));
      setDaemonToken(localStorage.getItem("pacy_secret_token") || "");

      // Hydrate non-secret operator preferences from Pacy Labs Supabase when signed in
      try {
        const resp = await authedFetch("/user/settings");
        if (!active || !resp.ok) return;
        const data = await resp.json();
        const s = data?.settings;
        if (s && active) {
          if (s.default_policy) {
            const p = normalizePolicy(s.default_policy);
            setAccessPolicy(p);
            localStorage.setItem("pacy_access_policy", p);
          }
          if (s.preferred_base_url && !localBaseUrl) {
            setBaseUrl(s.preferred_base_url);
          }
          if (s.preferred_model_name && !localModelName) {
            setModelName(s.preferred_model_name);
          }
        }
      } catch {
        // optional cloud sync
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  const handleSaveToken = () => {
    storeSharedToken(daemonToken);
    setTokenSaved(true);
    setTimeout(() => setTokenSaved(false), 2500);
  };

  const handlePolicyChange = (val: "full_access" | "safe_coding" | "read_only") => {
    setAccessPolicy(val);
    localStorage.setItem("pacy_access_policy", val);
  };

  const handleApplyPreset = (preset: ModelPreset) => {
    setBaseUrl(preset.baseUrl);
    setModelName(preset.defaultModel);
    setDiscoveredModels([]);
    setDiscoverError("");
  };

  const handleDiscoverModels = async () => {
    setDiscovering(true);
    setDiscoverError("");
    setDiscoveredModels([]);
    try {
      const res = await authedFetch("/discover-models", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          base_url: baseUrl,
          api_key: apiKey || "EMPTY",
        }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `Discovery failed (HTTP ${res.status})`);
      }
      const data = await res.json();
      const ids: string[] = (data.models || []).map((m: { id: string }) => m.id).filter(Boolean);
      if (ids.length === 0) {
        setDiscoverError("Endpoint reachable, but returned 0 models.");
      } else {
        setDiscoveredModels(ids.slice(0, 12));
        setModelName(ids[0]);
      }
    } catch (e: unknown) {
      setDiscoverError(
        e instanceof Error ? e.message : "Ensure the backend daemon is running to query live provider models."
      );
    } finally {
      setDiscovering(false);
    }
  };

  const handleSaveBYOK = async () => {
    localStorage.setItem("pacy_byok_base_url", baseUrl);
    localStorage.setItem("pacy_byok_api_key", apiKey);
    localStorage.setItem("pacy_byok_model_name", modelName);
    localStorage.setItem("pacy_access_policy", accessPolicy);

    try {
      const [cfgResp, prefResp] = await Promise.all([
        authedFetch("/config", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            base_url: baseUrl,
            api_key: apiKey,
            model_name: modelName,
          }),
        }),
        authedFetch("/user/settings", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            default_policy: accessPolicy,
            preferred_model_name: modelName,
            preferred_base_url: baseUrl,
          }),
        }).catch(() => null),
      ]);
      if (cfgResp.ok) {
        const prefData = prefResp && prefResp.ok ? await prefResp.json().catch(() => null) : null;
        setSaveMessage({
          type: "ok",
          text: prefData?.persisted
            ? "Saved locally, synced to daemon, and backed up to Pacy Labs Supabase!"
            : "Saved locally and synced to daemon!",
        });
      } else {
        const body = await cfgResp.json().catch(() => ({}));
        setSaveMessage({
          type: "warn",
          text: `Saved locally, but daemon sync returned HTTP ${cfgResp.status} (${body.detail || "unauthorized"}).`,
        });
      }
    } catch {
      setSaveMessage({
        type: "warn",
        text: "Saved locally in browser (daemon unreachable for live sync).",
      });
    }

    setTimeout(() => setSaveMessage(null), 4000);
  };

  const filteredPresets =
    activeCategory === "All" ? PRESETS : PRESETS.filter((p) => p.category === activeCategory);

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 py-8 sm:py-10 w-full">
      <div className="mb-8">
        <h1 className="text-2xl sm:text-3xl font-bold text-white mb-2 flex items-center gap-2">
          <Key className="w-7 h-7 text-blue-400" /> SOTA Model Providers &amp; Compute Presets
        </h1>
        <p className="text-sm text-slate-400">
          Configure wafer-scale engines (Cerebras, Groq), open reasoning models (DeepSeek-R1, Qwen-Coder, Mistral Large),
          and dedicated cloud GPU clusters (RunPod, Lambda, Fireworks).
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-8">
        {/* Left: Active Session Settings */}
        <div className="lg:col-span-4 bg-white/5 border border-white/10 rounded-2xl p-6 backdrop-blur-xl h-fit">
          <h2 className="text-base font-semibold text-white mb-4 flex items-center gap-2">
            <Server className="w-4 h-4 text-indigo-400" /> Active Session Settings
          </h2>

          <div className="space-y-4">
            <div>
              <label htmlFor="policy-select" className="block text-xs font-semibold text-slate-300 mb-1">
                Execution Capability Policy
              </label>
              <select
                id="policy-select"
                className="w-full px-3.5 py-2 rounded-lg bg-black/50 border border-white/10 text-white text-xs font-mono focus:outline-none focus:border-blue-500"
                value={accessPolicy}
                onChange={(e) =>
                  handlePolicyChange(e.target.value as "full_access" | "safe_coding" | "read_only")
                }
              >
                <option value="full_access">Full Autonomous (Shell, File I/O, Patch, Media)</option>
                <option value="safe_coding">Safe Coding (File Edits &amp; AST, No Shell)</option>
                <option value="read_only">Read-Only Audit (Inspect Code Only)</option>
              </select>
              <p className="text-[10px] text-slate-400 mt-1">
                Default capability policy applied when launching new Agent Console runs.
              </p>
            </div>

            <div>
              <label htmlFor="daemon-token-input" className="block text-xs font-semibold text-slate-300 mb-1">
                Daemon Access Token
              </label>
              <div className="flex gap-2">
                <input
                  id="daemon-token-input"
                  type="password"
                  value={daemonToken}
                  placeholder="PACY_SECRET_TOKEN (empty for local dev)"
                  onChange={(e) => setDaemonToken(e.target.value)}
                  className="flex-1 px-3.5 py-2 rounded-lg bg-black/50 border border-white/10 text-white text-xs font-mono focus:outline-none focus:border-blue-500"
                />
                <button
                  type="button"
                  onClick={handleSaveToken}
                  className={`px-3 py-2 rounded-lg text-xs font-semibold transition-all cursor-pointer ${
                    tokenSaved ? "bg-emerald-600 text-white" : "bg-white/10 hover:bg-white/20 text-white"
                  }`}
                >
                  {tokenSaved ? "Saved" : "Save"}
                </button>
              </div>
              <p className="text-[10px] text-slate-400 mt-1">
                Stored only in this browser; required when the daemon enforces shared-token auth.
              </p>
            </div>

            <div>
              <label htmlFor="base-url-input" className="block text-xs font-semibold text-slate-300 mb-1">
                API Base URL (OpenAI-compatible)
              </label>
              <input
                id="base-url-input"
                type="text"
                value={baseUrl}
                placeholder="https://api.cerebras.ai/v1 or http://runpod-ip:8000/v1"
                onChange={(e) => setBaseUrl(e.target.value)}
                className="w-full px-3.5 py-2 rounded-lg bg-black/50 border border-white/10 text-white text-xs font-mono focus:outline-none focus:border-blue-500"
              />
            </div>

            <div>
              <label htmlFor="api-key-input" className="block text-xs font-semibold text-slate-300 mb-1">
                API Key (BYOK)
              </label>
              <input
                id="api-key-input"
                type="password"
                value={apiKey}
                placeholder="csk-... / gsk_... / EMPTY"
                onChange={(e) => setApiKey(e.target.value)}
                className="w-full px-3.5 py-2 rounded-lg bg-black/50 border border-white/10 text-white text-xs font-mono focus:outline-none focus:border-blue-500"
              />
            </div>

            <div>
              <div className="flex items-center justify-between mb-1">
                <label htmlFor="model-name-input" className="block text-xs font-semibold text-slate-300">
                  Model Identifier
                </label>
                <button
                  type="button"
                  disabled={discovering}
                  onClick={handleDiscoverModels}
                  className="text-[11px] text-blue-400 hover:underline flex items-center gap-1 cursor-pointer font-mono disabled:opacity-50"
                >
                  {discovering ? <Loader2 className="w-3 h-3 animate-spin" /> : <Sparkles className="w-3 h-3" />}
                  {discovering ? "Discovering…" : "Auto-Discover Live Models"}
                </button>
              </div>
              <input
                id="model-name-input"
                type="text"
                value={modelName}
                placeholder="e.g. deepseek-r1, qwen2.5-coder-32b-instruct"
                onChange={(e) => setModelName(e.target.value)}
                className="w-full px-3.5 py-2 rounded-lg bg-black/50 border border-white/10 text-white text-xs font-mono focus:outline-none focus:border-blue-500"
              />
              {discoverError && (
                <p role="alert" className="mt-1.5 text-[11px] text-rose-400 flex items-center gap-1">
                  <AlertCircle className="w-3 h-3 shrink-0" /> {discoverError}
                </p>
              )}
              {discoveredModels.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {discoveredModels.map((id) => (
                    <button
                      key={id}
                      type="button"
                      onClick={() => setModelName(id)}
                      className={`text-[10px] font-mono px-2 py-0.5 rounded border cursor-pointer transition-colors ${
                        modelName === id
                          ? "bg-blue-600/20 border-blue-500 text-blue-300"
                          : "bg-white/5 border-white/10 text-slate-300 hover:border-white/25"
                      }`}
                    >
                      {id}
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className="pt-2">
              <button
                type="button"
                onClick={handleSaveBYOK}
                className="w-full py-2.5 rounded-lg bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-500 hover:to-indigo-500 text-white text-xs font-semibold flex items-center justify-center gap-2 shadow-md cursor-pointer transition-all"
              >
                <Save className="w-4 h-4" /> Save Active Configuration
              </button>

              {saveMessage && (
                <p
                  role="status"
                  className={`text-[11px] flex items-center justify-center gap-1.5 font-medium mt-2.5 text-center ${
                    saveMessage.type === "ok" ? "text-emerald-400" : "text-amber-300"
                  }`}
                >
                  {saveMessage.type === "ok" ? (
                    <CheckCircle className="w-3.5 h-3.5 shrink-0" />
                  ) : (
                    <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                  )}
                  {saveMessage.text}
                </p>
              )}
            </div>
          </div>
        </div>

        {/* Right: SOTA Provider Presets */}
        <div className="lg:col-span-8 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-semibold text-white flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-violet-400" /> Frontier Ecosystem Presets
            </h2>

            <div className="flex flex-wrap gap-1 text-xs">
              {CATEGORIES.map((cat) => (
                <button
                  key={cat}
                  type="button"
                  onClick={() => setActiveCategory(cat)}
                  className={`px-2.5 py-1 rounded-md transition-colors cursor-pointer ${
                    activeCategory === cat
                      ? "bg-blue-600 text-white font-semibold"
                      : "bg-white/5 text-slate-400 hover:text-white"
                  }`}
                >
                  {cat}
                </button>
              ))}
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
            {filteredPresets.map((preset) => {
              const selected = modelName === preset.defaultModel && baseUrl === preset.baseUrl;
              return (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => handleApplyPreset(preset)}
                  aria-pressed={selected}
                  className={`text-left p-4 rounded-xl border cursor-pointer transition-all flex flex-col justify-between ${
                    selected
                      ? "bg-blue-600/10 border-blue-500 shadow-md"
                      : "bg-white/5 border-white/10 hover:border-white/20"
                  }`}
                >
                  <div>
                    <div className="flex items-center justify-between mb-1.5 gap-2">
                      <h3 className="text-xs font-bold text-white tracking-tight">{preset.name}</h3>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-500/10 text-emerald-400 font-mono border border-emerald-500/20 shrink-0">
                        {preset.speed}
                      </span>
                    </div>

                    <p className="text-[10px] text-slate-400 mb-2 font-mono">
                      Provider: {preset.provider}
                    </p>

                    <p className="text-[11px] text-slate-300 leading-snug mb-3">{preset.description}</p>
                  </div>

                  <div className="pt-2 border-t border-white/5 flex items-center justify-between text-[10px] font-mono text-slate-400 w-full">
                    <span className="truncate max-w-[200px]">Model: {preset.defaultModel}</span>
                    <span className="text-blue-400">{selected ? "Selected" : "Select"}</span>
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}
