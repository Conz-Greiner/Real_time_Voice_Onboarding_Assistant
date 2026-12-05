"use client";

/** Main page: start screen -> live voice session (waveform, controls, HUD, transcript). */
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import Controls from "@/components/Controls";
import LatencyHud from "@/components/LatencyHud";
import StatusBadge from "@/components/StatusBadge";
import SummaryModal from "@/components/SummaryModal";
import TranscriptPanel from "@/components/TranscriptPanel";
import Waveform from "@/components/Waveform";
import { useVoiceAgent } from "@/lib/useVoiceAgent";
import { apiBase } from "@/lib/types";
import type { MicMode } from "@/lib/types";

export default function HomePage() {
  const ava = useVoiceAgent();
  const [started, setStarted] = useState(false);
  const [pickMode, setPickMode] = useState<MicMode>("auto");
  const [summaryHidden, setSummaryHidden] = useState(false);
  const [targetMs, setTargetMs] = useState(500);

  // Ask the server for its latency budget so the HUD marker matches config.
  useEffect(() => {
    let alive = true;
    fetch(`${apiBase()}/api/health`)
      .then((r) => (r.ok ? r.json() : null))
      .then((h: { targetResponseMs?: number } | null) => {
        if (alive && h?.targetResponseMs) setTargetMs(h.targetResponseMs);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  const handleStart = useCallback(
    (mode: MicMode) => {
      setStarted(true);
      setSummaryHidden(false);
      ava.start(mode);
    },
    [ava]
  );

  const handleNewCall = useCallback(() => {
    ava.newCall();
    setStarted(false);
    setSummaryHidden(false);
  }, [ava]);

  const showStart =
    !started || (ava.status === "disconnected" && ava.agentState !== "ended" && !ava.summary);

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <span className="logo" aria-hidden>
            AVA
          </span>
          <div>
            <h1>Customer Onboarding Voice Agent</h1>
            <p className="muted">
              Real-time pipeline · target &lt; {targetMs} ms · barge-in enabled
            </p>
          </div>
        </div>
        <div className="topbar-right">
          <StatusBadge status={ava.status} agentState={ava.agentState} />
          <Link className="btn btn-ghost" href="/history">
            History
          </Link>
        </div>
      </header>

      {showStart ? (
        <StartCard current={pickMode} onPick={setPickMode} onStart={handleStart} />
      ) : (
        <main className="live">
          <div className="live-left">
            <section className="stage panel">
              <Waveform engine={ava.engine} state={ava.agentState} />
              <p className="stage-caption muted">
                {ava.agentState === "listening" && "Go ahead — I'm listening."}
                {ava.agentState === "processing" && "Working on it…"}
                {ava.agentState === "speaking" && "Speaking — talk to interrupt."}
                {ava.agentState === "idle" && "Standby."}
                {ava.agentState === "reconnecting" && "Connection hiccup — hold on…"}
                {ava.agentState === "ended" && "Call ended."}
              </p>
            </section>

            <Controls
              status={ava.status}
              mode={ava.mode}
              agentState={ava.agentState}
              micActive={ava.micActive}
              onSwitchMode={ava.switchMode}
              onToggleMic={ava.toggleMic}
              onPttDown={ava.pttDown}
              onPttUp={ava.pttUp}
              onInterrupt={ava.interrupt}
              onEndCall={ava.endCall}
            />

            <LatencyHud last={ava.metrics} avg={ava.avgMetrics} targetMs={targetMs} />
          </div>

          <div className="live-right">
            <TranscriptPanel items={ava.items} flow={ava.flow} />
          </div>
        </main>
      )}

      {ava.summary && !summaryHidden && (
        <SummaryModal
          summary={ava.summary}
          onNewCall={handleNewCall}
          onClose={() => setSummaryHidden(true)}
        />
      )}

      {ava.error && (
        <div className="toast" role="alert">
          <span>{ava.error}</span>
          <button type="button" className="btn btn-ghost" onClick={ava.dismissError}>
            Dismiss
          </button>
        </div>
      )}
    </div>
  );
}

function StartCard({
  current,
  onPick,
  onStart,
}: {
  current: MicMode;
  onPick: (m: MicMode) => void;
  onStart: (m: MicMode) => void;
}) {
  return (
    <main className="startcard panel">
      <h2>Start a voice session</h2>
      <p className="muted">
        The assistant greets you, verifies your identity, and answers account
        questions using the mock CRM. Speak naturally — interrupt any time.
      </p>

      <div className="mode-pick" role="radiogroup" aria-label="Microphone mode">
        <button
          type="button"
          role="radio"
          aria-checked={current === "auto"}
          className={"mode-card " + (current === "auto" ? "on" : "")}
          onClick={() => onPick("auto")}
        >
          <h3>Always listening</h3>
          <p className="muted">
            Server-side VAD detects when you finish a sentence and reacts
            automatically. Natural, hands-free.
          </p>
        </button>
        <button
          type="button"
          role="radio"
          aria-checked={current === "ptt"}
          className={"mode-card " + (current === "ptt" ? "on" : "")}
          onClick={() => onPick("ptt")}
        >
          <h3>Push to talk</h3>
          <p className="muted">
            Hold the button while you speak; release to send. Lowest-latency,
            zero false triggers.
          </p>
        </button>
      </div>

      <button
        type="button"
        className="btn btn-primary btn-big"
        onClick={() => onStart(current)}
      >
        Connect &amp; start
      </button>

      <div className="startcard-users">
        <p className="muted">Try one of the sample callers:</p>
        <ul>
          <li>
            <b>John Doe</b> — balance $5,400.00, recent purchase: MacBook Pro
          </li>
          <li>
            <b>Sarah Chen</b> — balance $12,850.50, recent purchase: Sony WH-1000XM5
          </li>
          <li>
            <b>Marcus Webb</b> — balance $320.75, recent purchase: Anker power bank
          </li>
        </ul>
      </div>
    </main>
  );
}
