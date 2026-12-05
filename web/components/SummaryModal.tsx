"use client";

/** End-of-call summary modal: outcome, latency stats, tool calls, transcript. */
import type { CallSummary } from "@/lib/types";

const OUTCOME_LABEL: Record<string, string> = {
  completed: "Completed",
  escalated: "Escalated to human agent",
  abandoned: "Abandoned",
};

function fmtDuration(s: number): string {
  const m = Math.floor(s / 60);
  const sec = Math.round(s % 60);
  return m > 0 ? `${m}m ${sec}s` : `${sec}s`;
}

function fmtTime(iso: string): string {
  try {
    return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  } catch {
    return iso;
  }
}

export default function SummaryModal({
  summary,
  onNewCall,
  onClose,
}: {
  summary: CallSummary;
  onNewCall: () => void;
  onClose: () => void;
}) {
  const stats: Array<[string, string]> = [
    ["Duration", fmtDuration(summary.durationS)],
    ["Turns", String(summary.turns)],
    ["Avg engine response", summary.avgResponseMs != null ? `${Math.round(summary.avgResponseMs)} ms` : "—"],
    ["Identity verified", summary.verified ? "Yes" : "No"],
  ];

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Call summary">
      <div className="modal">
        <header className="modal-head">
          <div>
            <h2>Call summary</h2>
            <p className="muted">
              {fmtTime(summary.startedAt)} → {fmtTime(summary.endedAt)} ·{" "}
              {summary.userName ? `caller: ${summary.userName}` : "unidentified caller"}
            </p>
          </div>
          <button type="button" className="btn btn-ghost" onClick={onClose} aria-label="Close">
            ✕
          </button>
        </header>

        <div className={`outcome ${summary.verified ? "ok" : ""}`}>
          {OUTCOME_LABEL[summary.outcome] ?? summary.outcome}
        </div>

        <dl className="stat-grid">
          {stats.map(([k, v]) => (
            <div className="stat" key={k}>
              <dt>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>

        {summary.toolCalls.length > 0 && (
          <div className="modal-tools">
            <h4>Tool calls</h4>
            <div className="hud-chips">
              {summary.toolCalls.map((t, i) => (
                <span className={`chip ${t.ok ? "" : "chip-bad"}`} key={i}>
                  {t.name}
                </span>
              ))}
            </div>
          </div>
        )}

        <div className="modal-transcript">
          <h4>Transcript</h4>
          {summary.transcript.length === 0 ? (
            <p className="muted">No speech was captured in this call.</p>
          ) : (
            summary.transcript.map((t, i) => (
              <p className="tl" key={i}>
                <b className={t.role === "user" ? "u" : "a"}>
                  {t.role === "user" ? "Caller" : "Ava"}:
                </b>{" "}
                {t.text}
                {t.interrupted ? " (interrupted)" : ""}
              </p>
            ))
          )}
        </div>

        <footer className="modal-foot">
          <button type="button" className="btn btn-primary" onClick={onNewCall}>
            New call
          </button>
          <a className="btn btn-ghost" href="/history">
            View history
          </a>
        </footer>
      </div>
    </div>
  );
}
