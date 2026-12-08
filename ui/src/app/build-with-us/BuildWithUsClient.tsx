"use client";

import { useState } from "react";
import { MessageSquare, Mail, Copy, Check, Sparkles, Shield, Cpu, Zap } from "lucide-react";

export default function BuildWithUsClient() {
  const [formData, setFormData] = useState({
    name: "",
    phone: "",
    category: "AI Automation & Custom Harness",
    budget: "₦3M - ₦10M Enterprise",
    referenceUrl: "",
    vision: "",
  });

  const [copied, setCopied] = useState(false);
  const [validationError, setValidationError] = useState("");

  const validateRequired = (): boolean => {
    if (!formData.name.trim() || !formData.phone.trim()) {
      setValidationError("Please enter both your Full Name and Phone / WhatsApp before sending your brief.");
      return false;
    }
    setValidationError("");
    return true;
  };

  const formatBrief = () => {
    return `*Project Brief for Pacy Labs*
-----------------------------
*Client Name:* ${formData.name || "N/A"}
*WhatsApp / Phone:* ${formData.phone || "N/A"}
*Project Category:* ${formData.category}
*Target Budget Range:* ${formData.budget}
*Reference Links:* ${formData.referenceUrl || "N/A"}

*Project Vision & Scope:*
${formData.vision || "No additional vision details provided."}`;
  };

  const handleWhatsApp = () => {
    if (!validateRequired()) return;
    const text = encodeURIComponent(formatBrief());
    window.open(`https://wa.me/2348107036120?text=${text}`, "_blank", "noopener,noreferrer");
  };

  const handleEmail = () => {
    if (!validateRequired()) return;
    const subject = encodeURIComponent(`New Project Brief: ${formData.category} - ${formData.name}`);
    const body = encodeURIComponent(formatBrief());
    window.location.href = `mailto:pacy@ourmenuos.online?subject=${subject}&body=${body}`;
  };

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(formatBrief());
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setValidationError("Clipboard access denied by browser.");
    }
  };

  return (
    <div className="max-w-6xl mx-auto px-6 py-12">
      {/* Hero Section */}
      <div className="text-center max-w-3xl mx-auto mb-16">
        <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-blue-500/10 border border-blue-500/20 text-blue-400 text-xs font-semibold uppercase tracking-wider mb-4">
          <Sparkles className="w-3.5 h-3.5" /> High-Impact Engineering
        </div>
        <h1 className="text-4xl sm:text-5xl font-extrabold tracking-tight bg-gradient-to-r from-white via-slate-200 to-blue-400 bg-clip-text text-transparent mb-4">
          Build Your Next High-Impact Platform With Us
        </h1>
        <p className="text-base sm:text-lg text-slate-400 leading-relaxed">
          Partner with Pacy Labs to design, architect, and deploy custom autonomous AI agents, enterprise web applications, and resilient digital infrastructure.
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-10">
        {/* Interactive Brief Form */}
        <div className="lg:col-span-7 bg-white/5 border border-white/10 rounded-2xl p-6 sm:p-8 backdrop-blur-xl shadow-2xl">
          <h2 className="text-xl font-bold text-white mb-6 flex items-center gap-2">
            Configure Your Project Brief
          </h2>

          <div className="space-y-4">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label className="block text-xs font-semibold text-slate-300 mb-1">
                  Full Name <span className="text-rose-400">*</span>
                </label>
                <input
                  type="text"
                  required
                  placeholder="e.g. Alex Vance"
                  value={formData.name}
                  onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                  className="w-full px-3 py-2 rounded-lg bg-black/40 border border-white/10 text-white text-sm focus:outline-none focus:border-blue-500 transition-colors"
                />
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-300 mb-1">
                  Phone / WhatsApp <span className="text-rose-400">*</span>
                </label>
                <input
                  type="text"
                  required
                  placeholder="+234..."
                  value={formData.phone}
                  onChange={(e) => setFormData({ ...formData, phone: e.target.value })}
                  className="w-full px-3 py-2 rounded-lg bg-black/40 border border-white/10 text-white text-sm focus:outline-none focus:border-blue-500 transition-colors"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label className="block text-xs font-semibold text-slate-300 mb-1">Project Category</label>
                <select
                  value={formData.category}
                  onChange={(e) => setFormData({ ...formData, category: e.target.value })}
                  className="w-full px-3 py-2 rounded-lg bg-black/40 border border-white/10 text-white text-sm focus:outline-none focus:border-blue-500 transition-colors"
                >
                  <option value="AI Automation & Custom Harness">AI Automation & Custom Harness</option>
                  <option value="Custom Web App / SaaS">Custom Web App / SaaS</option>
                  <option value="E-Commerce & Digital Storefront">E-Commerce & Digital Storefront</option>
                  <option value="Mobile Application">Mobile Application</option>
                  <option value="Enterprise Architecture & APIs">Enterprise Architecture & APIs</option>
                </select>
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-300 mb-1">Estimated Budget</label>
                <select
                  value={formData.budget}
                  onChange={(e) => setFormData({ ...formData, budget: e.target.value })}
                  className="w-full px-3 py-2 rounded-lg bg-black/40 border border-white/10 text-white text-sm focus:outline-none focus:border-blue-500 transition-colors"
                >
                  <option value="< ₦1M MVP">&lt; ₦1M MVP</option>
                  <option value="₦1M - ₦3M Growth">₦1M - ₦3M Growth</option>
                  <option value="₦3M - ₦10M Enterprise">₦3M - ₦10M Enterprise</option>
                  <option value="Custom / High Scale Enterprise">Custom / High Scale Enterprise</option>
                </select>
              </div>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-300 mb-1">Reference Website / Figma (Optional)</label>
              <input
                type="text"
                placeholder="https://..."
                value={formData.referenceUrl}
                onChange={(e) => setFormData({ ...formData, referenceUrl: e.target.value })}
                className="w-full px-3 py-2 rounded-lg bg-black/40 border border-white/10 text-white text-sm focus:outline-none focus:border-blue-500 transition-colors"
              />
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-300 mb-1">
                Project Vision & Key Requirements
              </label>
              <textarea
                rows={4}
                placeholder="Describe your objectives, timeline, integrations, or specific agentic capabilities needed..."
                value={formData.vision}
                onChange={(e) => setFormData({ ...formData, vision: e.target.value })}
                className="w-full px-3 py-2 rounded-lg bg-black/40 border border-white/10 text-white text-sm focus:outline-none focus:border-blue-500 transition-colors"
              />
            </div>

            {validationError && (
              <p role="alert" className="text-xs text-rose-400 bg-rose-500/10 border border-rose-500/20 rounded-lg px-3 py-2">
                {validationError}
              </p>
            )}

            {/* Action Triggers */}
            <div className="pt-4 flex flex-col sm:flex-row gap-3">
              <button
                type="button"
                onClick={handleWhatsApp}
                className="flex-1 flex items-center justify-center gap-2 px-4 py-2.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold text-sm shadow-md transition-all cursor-pointer"
              >
                <MessageSquare className="w-4 h-4" /> WhatsApp Brief
              </button>

              <button
                type="button"
                onClick={handleEmail}
                className="flex-1 flex items-center justify-center gap-2 px-4 py-2.5 rounded-lg bg-blue-600 hover:bg-blue-500 text-white font-semibold text-sm shadow-md transition-all cursor-pointer"
              >
                <Mail className="w-4 h-4" /> Send Direct Email
              </button>

              <button
                type="button"
                onClick={handleCopy}
                className="px-4 py-2.5 rounded-lg bg-white/10 hover:bg-white/20 text-white font-semibold text-sm border border-white/10 transition-all cursor-pointer flex items-center justify-center gap-2"
                title="Copy formatted brief"
              >
                {copied ? <Check className="w-4 h-4 text-emerald-400" /> : <Copy className="w-4 h-4" />}
                {copied ? "Copied" : "Copy"}
              </button>
            </div>
          </div>
        </div>

        {/* Feature Showcase ("Why Build With Us?") */}
        <div className="lg:col-span-5 flex flex-col justify-between space-y-6">
          <div className="bg-white/5 border border-white/10 rounded-2xl p-6 sm:p-8 backdrop-blur-xl">
            <h3 className="text-xl font-bold text-white mb-6">Why Build With Pacy Labs?</h3>
            <ul className="space-y-5 text-sm text-slate-300">
              <li className="flex items-start gap-3">
                <div className="p-2 rounded-lg bg-blue-500/10 border border-blue-500/20 text-blue-400 mt-0.5">
                  <Zap className="w-4 h-4" />
                </div>
                <div>
                  <h4 className="font-semibold text-white">Modern Tech Stack</h4>
                  <p className="text-slate-400 text-xs mt-0.5">Next.js 16, React 19, FastAPI microservices, and distributed cloud inference.</p>
                </div>
              </li>

              <li className="flex items-start gap-3">
                <div className="p-2 rounded-lg bg-violet-500/10 border border-violet-500/20 text-violet-400 mt-0.5">
                  <Cpu className="w-4 h-4" />
                </div>
                <div>
                  <h4 className="font-semibold text-white">Advanced Agentic Workflows</h4>
                  <p className="text-slate-400 text-xs mt-0.5">Autonomous planning, sandboxed execution, SWE-bench level tooling, and multi-modal pipelines.</p>
                </div>
              </li>

              <li className="flex items-start gap-3">
                <div className="p-2 rounded-lg bg-emerald-500/10 border border-emerald-500/20 text-emerald-400 mt-0.5">
                  <Shield className="w-4 h-4" />
                </div>
                <div>
                  <h4 className="font-semibold text-white">Bank-Grade Resilience</h4>
                  <p className="text-slate-400 text-xs mt-0.5">Enterprise security, safe execution boundaries, and isolated container environments.</p>
                </div>
              </li>
            </ul>
          </div>

          <div className="p-6 rounded-2xl border border-white/10 bg-gradient-to-r from-blue-900/20 via-indigo-900/20 to-purple-900/20 text-center">
            <p className="text-xs text-slate-400 uppercase tracking-widest font-semibold mb-1">Direct Engineering Leadership</p>
            <a
              href="mailto:pacy@ourmenuos.online"
              className="text-blue-400 font-mono text-sm hover:underline"
            >
              pacy@ourmenuos.online
            </a>
          </div>
        </div>
      </div>
    </div>
  );
}
