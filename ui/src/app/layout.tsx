import type { Metadata } from "next";
import Link from "next/link";
import { TopNav } from "@/components/TopNav";
import "./globals.css";

export const metadata: Metadata = {
  title: "TOWIU | Autonomous Multi-Modal Agent Platform",
  description: "Next-generation autonomous coding, planning, and multi-modal intelligence harness by Pacy Labs.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="dark">
      <body className="flex flex-col min-h-dvh bg-[var(--background)] text-[var(--foreground)] antialiased">
        <TopNav />

        <main className="flex-1 flex flex-col min-h-0">{children}</main>

        <footer className="border-t border-white/10 bg-[#03060f] py-3.5 px-6 text-center text-xs text-slate-500 flex flex-col sm:flex-row items-center justify-between gap-3">
          <p>© 2026 Pacy Labs. All rights reserved.</p>
          <p className="flex items-center gap-1 text-slate-400">
            Need a custom platform?{" "}
            <Link
              href="/build-with-us"
              className="text-blue-400 hover:underline font-semibold transition-colors"
            >
              Build With Us (Pacy Labs)
            </Link>
          </p>
        </footer>
      </body>
    </html>
  );
}
