import type { Metadata } from "next";
import BuildWithUsClient from "./BuildWithUsClient";

export const metadata: Metadata = {
  title: "Build With Us | Pacy Labs",
  description: "Partner with Pacy Labs to build high-performance digital platforms, AI automation, and modern web applications.",
};

export default function BuildWithUsPage() {
  return (
    <div className="min-h-screen bg-[var(--background)] text-[var(--foreground)]">
      <BuildWithUsClient />
    </div>
  );
}
