"use client";

/** Session controls: mode switch, mic (auto) / hold-to-talk (PTT), interrupt, end call. */
import type { AgentState, MicMode } from "@/lib/types";

interface ControlsProps {
  status: "disconnected" | "connecting" | "ready" | "reconnecting";
  mode: MicMode;
  agentState: AgentState;
  micActive: boolean;
  onSwitchMode: (mode: MicMode) => void;
  onToggleMic: () => void;
  onPttDown: () => void;
  onPttUp: () => void;
  onInterrupt: () => void;
  onEndCall: () => void;
}

export default function Controls({
  status,
  mode,
  agentState,
  micActive,
  onSwitchMode,
  onToggleMic,
  onPttDown,
  onPttUp,
  onInterrupt,
  onEndCall,
}: ControlsProps) {
  const connected = status === "ready" || status === "reconnecting";
  const callOver = agentState === "ended";
  const live = connected && !callOver;

  return (
    <section className="controls panel">
      <div
        className="seg"
        role="tablist"
        aria-label="Microphone mode"
        data-disabled={!live}
      >
        <button
          type="button"
          role="tab"
          aria-selected={mode === "auto"}
          className={mode === "auto" ? "on" : ""}
          disabled={!live}
          onClick={() => onSwitchMode("auto")}
        >
          Auto VAD
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "ptt"}
          className={mode === "ptt" ? "on" : ""}
          disabled={!live}
          onClick={() => onSwitchMode("ptt")}
        >
          Push to talk
        </button>
      </div>

      {mode === "auto" ? (
        <button
          type="button"
          className={`btn ${micActive ? "btn-mic-on" : "btn-mic-off"}`}
          disabled={!live}
          onClick={onToggleMic}
        >
          <i>{micActive ? "🎙" : "🔇"}</i>
          {micActive ? "Mic on" : "Mic muted"}
        </button>
      ) : (
        <button
          type="button"
          className="btn btn-ptt"
          disabled={!live}
          onPointerDown={(e) => {
            e.preventDefault();
            onPttDown();
          }}
          onPointerUp={onPttUp}
          onPointerLeave={onPttUp}
          onPointerCancel={onPttUp}
          onContextMenu={(e) => e.preventDefault()}
        >
          Hold to talk
        </button>
      )}

      <button
        type="button"
        className="btn btn-ghost"
        disabled={agentState !== "speaking"}
        onClick={onInterrupt}
        title="Stop the assistant and take the floor"
      >
        Interrupt
      </button>

      <span className="controls-spacer" />

      <button
        type="button"
        className="btn btn-danger"
        disabled={!connected || callOver}
        onClick={onEndCall}
      >
        End call
      </button>
    </section>
  );
}
