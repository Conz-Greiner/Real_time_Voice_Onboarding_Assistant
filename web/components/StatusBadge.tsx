"use client";

/** Connection + agent state pill shown in the header. */
import type { AgentState } from "@/lib/types";

type Tone = "gray" | "amber" | "green" | "indigo" | "purple" | "red";

interface Badge {
  tone: Tone;
  label: string;
}

function badgeFor(
  status: "disconnected" | "connecting" | "ready" | "reconnecting",
  state: AgentState
): Badge {
  if (status === "connecting") return { tone: "amber", label: "Connecting" };
  if (status === "reconnecting" || state === "reconnecting")
    return { tone: "amber", label: "Reconnecting" };
  if (status === "disconnected")
    return { tone: state === "ended" ? "red" : "gray", label: state === "ended" ? "Call ended" : "Offline" };
  switch (state) {
    case "listening":
      return { tone: "green", label: "Listening" };
    case "processing":
      return { tone: "purple", label: "Thinking" };
    case "speaking":
      return { tone: "indigo", label: "Speaking" };
    case "ended":
      return { tone: "red", label: "Call ended" };
    default:
      return { tone: "green", label: "Ready" };
  }
}

export default function StatusBadge({
  status,
  agentState,
}: {
  status: "disconnected" | "connecting" | "ready" | "reconnecting";
  agentState: AgentState;
}) {
  const { tone, label } = badgeFor(status, agentState);
  return (
    <span className={`badge badge--${tone}`} role="status" aria-label={label}>
      <span className="dot" />
      {label}
    </span>
  );
}
