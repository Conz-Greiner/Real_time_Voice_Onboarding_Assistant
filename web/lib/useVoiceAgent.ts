"use client";

/** React binding for the VoiceAgent engine. */
import { useCallback, useEffect, useRef, useState } from "react";
import { VoiceAgent } from "./voiceAgent";
import type {
  AgentState,
  CallSummary,
  FlowInfo,
  MicMode,
  TurnMetrics,
} from "./types";

export interface TranscriptItem {
  key: string;
  role: "user" | "agent" | "tool";
  text: string;
  at: string;
  turnId: number;
  interrupted?: boolean;
  done?: boolean;
  toolName?: string;
}

export function useVoiceAgent() {
  const engineRef = useRef<VoiceAgent | null>(null);
  if (engineRef.current === null && typeof window !== "undefined") {
    engineRef.current = new VoiceAgent();
  }

  const [status, setStatus] = useState<
    "disconnected" | "connecting" | "ready" | "reconnecting"
  >("disconnected");
  const [agentState, setAgentState] = useState<AgentState>("idle");
  const [mode, setMode] = useState<MicMode>("auto");
  const [items, setItems] = useState<TranscriptItem[]>([]);
  const [metrics, setMetrics] = useState<TurnMetrics | null>(null);
  const [avgMetrics, setAvgMetrics] = useState<TurnMetrics | null>(null);
  const [flow, setFlow] = useState<FlowInfo | null>(null);
  const [summary, setSummary] = useState<CallSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [micActive, setMicActive] = useState(false);
  const metricsHistory = useRef<TurnMetrics[]>([]);

  useEffect(() => {
    const engine = engineRef.current;
    if (!engine) return;

    const offs: Array<() => void> = [
      engine.on("status", (s) => setStatus(s as typeof status)),
      engine.on("agentState", (s) => setAgentState(s as AgentState)),
      engine.on("mode", (m) => setMode(m as MicMode)),
      engine.on("error", (msg) => setError(String(msg))),
      engine.on("flow", (f) => setFlow(f as FlowInfo)),
      engine.on("summary", (c) => setSummary(c as CallSummary)),
      engine.on("metrics", (m) => {
        const met = m as TurnMetrics;
        setMetrics(met);
        metricsHistory.current = [...metricsHistory.current.slice(-19), met];
        const completed = metricsHistory.current.filter((x) => x.responseMs != null);
        if (completed.length > 0) {
          const avg = { ...met } as TurnMetrics;
          avg.sttMs = mean(completed.map((x) => x.sttMs));
          avg.llmTtftMs = mean(completed.map((x) => x.llmTtftMs ?? 0));
          avg.firstSentenceMs = mean(completed.map((x) => x.firstSentenceMs ?? 0));
          avg.responseMs = mean(completed.map((x) => x.responseMs ?? 0));
          avg.vadHangoverMs = mean(completed.map((x) => x.vadHangoverMs ?? 0));
          avg.playbackDelayMs = mean(completed.map((x) => x.playbackDelayMs ?? 0));
          setAvgMetrics(avg);
        }
      }),
      engine.on("userTranscript", (p) => {
        const d = p as { turnId: number; text: string };
        setItems((prev) => [
          ...prev,
          {
            key: `u-${d.turnId}`,
            role: "user",
            text: d.text,
            at: new Date().toISOString(),
            turnId: d.turnId,
          },
        ]);
      }),
      engine.on("agent.sentence", (p) => {
        const d = p as { turnId: number; text: string };
        setItems((prev) => {
          const last = prev[prev.length - 1];
          if (last && last.role === "agent" && last.turnId === d.turnId && !last.done) {
            const next = [...prev];
            next[next.length - 1] = { ...last, text: `${last.text} ${d.text}`.trim() };
            return next;
          }
          return [
            ...prev,
            {
              key: `a-${d.turnId}-${prev.length}`,
              role: "agent",
              text: d.text,
              at: new Date().toISOString(),
              turnId: d.turnId,
            },
          ];
        });
      }),
      engine.on("agentTurnEnd", (p) => {
        const d = p as { turnId: number; finishReason: string };
        setItems((prev) => {
          const next = [...prev];
          for (let i = next.length - 1; i >= 0; i -= 1) {
            if (next[i].role === "agent" && next[i].turnId === d.turnId) {
              next[i] = {
                ...next[i],
                done: true,
                interrupted: d.finishReason === "cancelled",
              };
              break;
            }
          }
          return next;
        });
      }),
      engine.on("toolCall", (p) => {
        const d = p as { turnId: number; name: string };
        setItems((prev) => [
          ...prev,
          {
            key: `t-${d.turnId}-${prev.length}`,
            role: "tool",
            text: "",
            at: new Date().toISOString(),
            turnId: d.turnId,
            toolName: d.name,
          },
        ]);
      }),
    ];

    return () => {
      offs.forEach((off) => off());
      engine.dispose();
      engineRef.current = null;
    };
  }, []);

  // ---- actions ----------------------------------------------------------

  const start = useCallback(async (m: MicMode) => {
    setError(null);
    try {
      await engineRef.current?.start(m);
      engineRef.current?.activateMic();
      setMicActive(true);
    } catch (e) {
      setError(
        e instanceof Error
          ? `Microphone unavailable: ${e.message}`
          : "Microphone unavailable."
      );
    }
  }, []);

  const stop = useCallback(() => {
    engineRef.current?.stop();
    setMicActive(false);
  }, []);

  const toggleMic = useCallback(() => {
    const engine = engineRef.current;
    if (!engine) return;
    if (engine.micActive) {
      engine.deactivateMic();
      setMicActive(false);
    } else {
      engine.activateMic();
      setMicActive(true);
    }
  }, []);

  const switchMode = useCallback((m: MicMode) => {
    engineRef.current?.setMode(m);
  }, []);

  const pttDown = useCallback(() => {
    engineRef.current?.pttPress();
  }, []);

  const pttUp = useCallback(() => {
    engineRef.current?.pttRelease();
  }, []);

  const interrupt = useCallback(() => {
    engineRef.current?.interrupt();
  }, []);

  const endCall = useCallback(() => {
    engineRef.current?.endCall();
    setMicActive(false);
  }, []);

  const newCall = useCallback(() => {
    if (typeof window !== "undefined") {
      window.sessionStorage.removeItem("ava.sessionId");
    }
    setSummary(null);
    setItems([]);
    setMetrics(null);
    setAvgMetrics(null);
    setFlow(null);
    metricsHistory.current = [];
    engineRef.current?.stop();
  }, []);

  const dismissError = useCallback(() => setError(null), []);

  return {
    engine: engineRef.current,
    status,
    agentState,
    mode,
    items,
    metrics,
    avgMetrics,
    flow,
    summary,
    error,
    micActive,
    start,
    stop,
    toggleMic,
    switchMode,
    pttDown,
    pttUp,
    interrupt,
    endCall,
    newCall,
    dismissError,
  };
}

function mean(xs: number[]): number {
  return xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : 0;
}
