import type { Metadata, Viewport } from "next";
import { Inter } from "next/font/google";
import "./globals.css";

const inter = Inter({ subsets: ["latin"], variable: "--font-inter", display: "swap" });

export const metadata: Metadata = {
  title: "Conversa — The AI front desk for healthcare",
  description:
    "Conversa answers every patient call in one ring. Ava books, reschedules and routes calls 24/7, works with your EHR, and hands off to staff with full context.",
  // Opt out of browser extensions that force dark mode (Dark Reader honours this).
  other: { "darkreader-lock": "true" },
  openGraph: {
    title: "Conversa — The AI front desk for healthcare",
    description: "Answer every patient call in one ring. Talk to Ava live in your browser.",
    type: "website",
  },
};

export const viewport: Viewport = {
  themeColor: "#ffffff",
  colorScheme: "only light",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" className={inter.variable}>
      <body className="font-sans">{children}</body>
    </html>
  );
}
