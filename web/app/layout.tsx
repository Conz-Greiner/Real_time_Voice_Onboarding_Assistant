import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Ava · Customer Onboarding Voice Agent",
  description:
    "Real-time voice assistant demo: Silero VAD + Whisper + vLLM + Kokoro, sub-500 ms turns, barge-in, latency HUD.",
};

export const viewport: Viewport = {
  themeColor: "#0b1020",
  width: "device-width",
  initialScale: 1,
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
