/** Shared WebSocket protocol types (mirror of server events). */

export type MicMode = "auto" | "ptt";
export type AgentState =
  | "idle"
  | "listening"
  | "processing"
  | "speaking"
  | "ended"
  | "reconnecting";

export interface TurnMetrics {
  turnId: number;
  userText: string;
  sttMs: number;
  llmTtftMs: number | null;
  firstSentenceMs: number | null;
  responseMs: number | null;
  vadHangoverMs: number | null;
  playbackDelayMs: number | null;
  cancelled: boolean;
  finish: string;
}

export interface TranscriptEntry {
  role: "user" | "agent";
  text: string;
  at: string;
  interrupted?: boolean;
}

export interface ToolCallEntry {
  name: string;
  arguments: Record<string, unknown>;
  ok: boolean;
  at: string;
}

export interface CallSummary {
  callId: string;
  startedAt: string;
  endedAt: string;
  durationS: number;
  outcome: string;
  userName: string | null;
  verified: boolean;
  turns: number;
  avgResponseMs: number | null;
  transcript: TranscriptEntry[];
  toolCalls: ToolCallEntry[];
}

export interface FlowInfo {
  stage: string;
  userName: string | null;
}

export type ServerEvent =
  | { type: "session.ready"; sessionId: string; mode: MicMode; resumed: boolean; voice: string; audioFormat: Record<string, unknown> }
  | { type: "state"; value: string }
  | { type: "user.transcript"; turnId: number; text: string }
  | { type: "agent.sentence"; turnId: number; text: string }
  | { type: "agent.turn.end"; turnId: number; finishReason: string }
  | { type: "tool.call"; turnId: number; name: string; arguments: Record<string, unknown> }
  | { type: "barge_in"; turnId: number }
  | { type: "metrics"; turnId: number; metrics: TurnMetrics }
  | { type: "flow.state"; stage: string; userName: string | null }
  | { type: "call.summary"; call: CallSummary }
  | { type: "error"; message: string; fatal: boolean }
  | { type: "pong"; t?: number }
  | { type: "mode.set"; ok: boolean; mode?: MicMode; reason?: string };

/** Client -> server JSON control messages. */
export type ClientControl =
  | { type: "session.begin"; mode: MicMode; resumeId?: string | null }
  | { type: "mode.set"; mode: MicMode }
  | { type: "ptt.press" }
  | { type: "ptt.release" }
  | { type: "interrupt" }
  | { type: "session.end" }
  | { type: "metrics.client"; turnId: number; playbackDelayMs: number }
  | { type: "ping"; t: number };

export const apiBase = (): string => {
  if (process.env.NEXT_PUBLIC_API_BASE) return process.env.NEXT_PUBLIC_API_BASE;
  if (typeof window === "undefined") return "http://localhost:8001";
  const proto = window.location.protocol === "https:" ? "https" : "http";
  return `${proto}://${window.location.hostname}:8001`;
};

export const wsUrl = (): string => {
  if (process.env.NEXT_PUBLIC_WS_URL) return process.env.NEXT_PUBLIC_WS_URL;
  if (typeof window === "undefined") return "ws://localhost:8001/ws";
  return `ws://${window.location.hostname}:8001/ws`;
};
