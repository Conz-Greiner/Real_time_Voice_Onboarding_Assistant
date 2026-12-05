"use client";

/** Per-stage latency breakdown with a 500 ms budget bar. */
import type { TurnMetrics } from "@/lib/types";

interface Stage {
  label: string;
  ms: number;
  color: string;
}

function stages(m: TurnMetrics): Stage[] {
  const ttft = m.llmTtftMs ?? 0;
  const sentence = Math.max(0, (m.firstSentenceMs ?? 0) - ttft);
  const tts = Math.max(0, (m.responseMs ?? 0) - (m.firstSentenceMs ?? 0));
  const playback = m.playbackDelayMs ?? 0;
  return [
    { label: "VAD hangover", ms: m.vadHangoverMs ?? 0, color: "#64748b" },
    { label: "STT", ms: m.sttMs ?? 0, color: "#6366f1" },
    { label: "LLM TTFT", ms: ttft, color: "#a855f7" },
    { label: "First sentence", ms: sentence, color: "#d946ef" },
    { label: "TTS first chunk", ms: tts, color: "#10b981" },
    { label: "Playback delay", ms: playback, color: "#f59e0b" },
  ];
}

export default function LatencyHud({
  last,
  avg,
  targetMs,
}: {
  last: TurnMetrics | null;
  avg: TurnMetrics | null;
  targetMs: number;
}) {
  const rows: Array<{ title: string; m: TurnMetrics | null }> = [
    { title: "Last turn", m: last },
    { title: "Session average", m: avg },
  ];

  return (
    <section className="hud panel">
      <div className="hud-head">
        <h3>Latency HUD</h3>
        <span className="hud-target">budget {targetMs} ms</span>
      </div>

      {rows.map(({ title, m }) => (
        <div key={title} className="hud-row">
          <div className="hud-row-title">
            <span>{title}</span>
            {m?.responseMs != null && (
              <span
                className={
                  "hud-total " +
                  (perceived(m) <= targetMs ? "good" : "warn")
                }
              >
                {Math.round(perceived(m))} ms perceived
              </span>
            )}
            {m?.responseMs != null && (
              <span className="hud-engine">{Math.round(m.responseMs)} ms engine</span>
            )}
          </div>
          {m ? (
            <>
              <BudgetBar m={m} targetMs={targetMs} />
              <div className="hud-chips">
                {stages(m).map((s) => (
                  <span key={s.label} className="chip">
                    <i style={{ background: s.color }} />
                    {s.label} <b>{Math.round(s.ms)}</b>
                  </span>
                ))}
              </div>
            </>
          ) : (
            <div className="hud-empty">no data yet</div>
          )}
        </div>
      ))}
    </section>
  );
}

function perceived(m: TurnMetrics): number {
  return (m.responseMs ?? 0) + (m.vadHangoverMs ?? 0) + (m.playbackDelayMs ?? 0);
}

function BudgetBar({ m, targetMs }: { m: TurnMetrics; targetMs: number }) {
  const parts = stages(m);
  const total = parts.reduce((a, s) => a + s.ms, 0);
  const scale = Math.max(total, targetMs * 1.15);
  return (
    <div className="budget">
      <div className="budget-track">
        {parts.map(
          (s) =>
            s.ms > 0 && (
              <div
                key={s.label}
                className="budget-seg"
                style={{ width: `${(s.ms / scale) * 100}%`, background: s.color }}
                title={`${s.label}: ${Math.round(s.ms)} ms`}
              />
            )
        )}
        <div className="budget-marker" style={{ left: `${(targetMs / scale) * 100}%` }} />
      </div>
      <div className="budget-caption">
        <span>{total > 0 ? `${Math.round(total)} ms total` : ""}</span>
      </div>
    </div>
  );
}
