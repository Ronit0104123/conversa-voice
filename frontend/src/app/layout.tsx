import type { Metadata, Viewport } from "next";
import { Inter } from "next/font/google";
import "./globals.css";

const inter = Inter({ subsets: ["latin"], variable: "--font-inter", display: "swap" });

const TITLE = "Conversa — Self-improving Hinglish voice agents";
const SUMMARY =
  "Hinglish voice agents that get better from their own calls: every turn measured, mistakes flagged automatically, and every fix tested on past calls before it ships.";

export const metadata: Metadata = {
  title: TITLE,
  description: SUMMARY,
  // Opt out of browser extensions that force dark mode (Dark Reader honours this).
  other: { "darkreader-lock": "true" },
  openGraph: { title: TITLE, description: SUMMARY, type: "website", siteName: "Conversa" },
  twitter: { card: "summary_large_image", title: TITLE, description: SUMMARY },
};

export const viewport: Viewport = {
  themeColor: "#ffffff",
  colorScheme: "only light",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    // Browser extensions (screen recorders, Grammarly) add attributes to <html> and
    // <body> before React loads; this ignores attribute differences on these two only.
    <html lang="en" className={inter.variable} suppressHydrationWarning>
      <body className="font-sans" suppressHydrationWarning>
        {children}
      </body>
    </html>
  );
}
