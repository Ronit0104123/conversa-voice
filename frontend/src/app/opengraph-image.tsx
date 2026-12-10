import { ImageResponse } from "next/og";

import { MARK_BACKGROUND, MARK_BARS } from "@/components/ui/Logo";

export const alt = "Conversa: self-improving Hinglish voice agents";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

/** The link preview: the mark, the name and the one-line pitch. */
export default function OpengraphImage() {
  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "center",
          padding: "0 96px",
          background: "#ffffff",
          color: "#0b1220",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 28 }}>
          <svg width="112" height="112" viewBox="0 0 32 32">
            <rect width="32" height="32" rx="8" fill={MARK_BACKGROUND} />
            {MARK_BARS.map(([x, top, bottom]) => (
              <path key={x} d={`M${x} ${top}V${bottom}`} stroke="#fff" strokeWidth="2.2" strokeLinecap="round" />
            ))}
          </svg>
          <div style={{ fontSize: 72, fontWeight: 700, letterSpacing: "-0.03em" }}>Conversa</div>
        </div>
        <div style={{ marginTop: 48, fontSize: 46, fontWeight: 700, letterSpacing: "-0.02em", lineHeight: 1.15 }}>
          Voice agents that get better from their own calls.
        </div>
        <div style={{ marginTop: 24, fontSize: 30, color: "#2a3345" }}>Self-improving Hinglish voice agents</div>
      </div>
    ),
    size,
  );
}
