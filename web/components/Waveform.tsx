"use client";

/** Scrolling mic-level waveform + output glow, drawn on canvas at 60 fps. */
import { useEffect, useRef } from "react";
import type { VoiceAgent } from "@/lib/voiceAgent";
import type { AgentState } from "@/lib/types";

const BARS = 56;

const STATE_COLOR: Record<string, string> = {
  idle: "#4b5563",
  listening: "#6366f1",
  processing: "#a855f7",
  speaking: "#10b981",
  reconnecting: "#f59e0b",
  ended: "#4b5563",
};

export default function Waveform({
  engine,
  state,
}: {
  engine: VoiceAgent | null;
  state: AgentState;
}) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const levels = useRef<number[]>(new Array(BARS).fill(0));
  const stateRef = useRef<AgentState>(state);
  stateRef.current = state;

  useEffect(() => {
    let raf = 0;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const draw = () => {
      const dpr = window.devicePixelRatio || 1;
      const w = canvas.clientWidth;
      const h = canvas.clientHeight;
      if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
        canvas.width = w * dpr;
        canvas.height = h * dpr;
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);

      const st = stateRef.current;
      const mic = engine ? engine.micLevel : 0;
      const out = engine ? engine.outputLevel() : 0;

      // scrolling history of combined level
      const level = Math.max(mic * 1.6, out * 3.2);
      levels.current.push(Math.min(1, level));
      levels.current.shift();

      const color = STATE_COLOR[st] ?? "#4b5563";
      const barW = w / BARS;
      const mid = h / 2;

      for (let i = 0; i < BARS; i++) {
        const v = levels.current[i];
        const barH = Math.max(3, v * (h * 0.72));
        const x = i * barW + barW * 0.18;
        const bw = barW * 0.64;
        const alpha = 0.35 + 0.65 * (i / BARS) * (0.4 + v);
        ctx.fillStyle = withAlpha(color, alpha);
        ctx.beginPath();
        ctx.roundRect(x, mid - barH / 2, bw, barH, 3);
        ctx.fill();
      }

      // output halo while the assistant speaks
      if (st === "speaking" && out > 0.01) {
        ctx.strokeStyle = withAlpha(color, Math.min(0.9, 0.25 + out * 2));
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.arc(w / 2, mid, Math.min(w, h) * 0.46 * (0.9 + out * 0.35), 0, Math.PI * 2);
        ctx.stroke();
      }

      raf = requestAnimationFrame(draw);
    };
    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, [engine]);

  return <canvas ref={canvasRef} className="waveform" aria-hidden />;
}

function withAlpha(hex: string, a: number): string {
  const r = parseInt(hex.slice(1, 3), 16);
  const g = parseInt(hex.slice(3, 5), 16);
  const b = parseInt(hex.slice(5, 7), 16);
  return `rgba(${r},${g},${b},${a.toFixed(3)})`;
}
