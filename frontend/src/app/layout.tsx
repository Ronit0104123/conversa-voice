import type { Metadata, Viewport } from "next";
import { Inter } from "next/font/google";
import "./globals.css";

const inter = Inter({ subsets: ["latin"], variable: "--font-inter", display: "swap" });

export const metadata: Metadata = {
  title: "Conversa — Build voice agents",
  description:
    "Build real-time voice agents: choose the speech-to-text, LLM and voice, tune interruptions and turn-taking, connect your APIs as tools, and test-call in the browser.",
  // Opt out of browser extensions that force dark mode (Dark Reader honours this).
  other: { "darkreader-lock": "true" },
  openGraph: {
    title: "Conversa — Build voice agents",
    description: "Pick STT, LLM and TTS, tune turn-taking, attach tools, and talk to your agent live in the browser.",
    type: "website",
    siteName: "Conversa",
  },
  twitter: {
    card: "summary",
    title: "Conversa — Build voice agents",
    description: "Pick STT, LLM and TTS, tune turn-taking, attach tools, and talk to your agent live in the browser.",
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
