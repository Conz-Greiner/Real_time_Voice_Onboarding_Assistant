"use client";

/** Call history: list from /api/calls, expandable transcript detail. */
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { apiBase } from "@/lib/types";
import type { CallSummary } from "@/lib/types";

type CallRow = Omit<CallSummary, "transcript" | "toolCalls"> &
  Partial<Pick<CallSummary, "transcript" | "toolCalls">>;

export default function HistoryPage() {
  const [calls, setCalls] = useState<CallRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [detail, setDetail] = useState<CallSummary | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const res = await fetch(`${apiBase()}/api/calls`);
      if (!res.ok) throw new Error(`server returned ${res.status}`);
      const data = (await res.json()) as { calls: CallRow[] };
      setCalls(data.calls);
    } catch (e) {
      setError(
        e instanceof Error
          ? `Could not load calls: ${e.message}. Is the backend running on :8001?`
          : "Could not load calls."
      );
      setCalls([]);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const toggle = async (id: string) => {
    if (openId === id) {
      setOpenId(null);
      setDetail(null);
      return;
    }
    setOpenId(id);
    setDetail(null);
    try {
      const res = await fetch(`${apiBase()}/api/calls/${encodeURIComponent(id)}`);
      const data = (await res.json()) as { call: CallSummary };
      setDetail(data.call);
    } catch {
      setDetail(null);
    }
  };

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <span className="logo" aria-hidden>
            AVA
          </span>
          <div>
            <h1>Call history</h1>
            <p className="muted">Persisted summaries from the SQLite calls table</p>
          </div>
        </div>
        <div className="topbar-right">
          <button type="button" className="btn btn-ghost" onClick={load}>
            Refresh
          </button>
          <Link className="btn btn-primary" href="/">
            New session
          </Link>
        </div>
      </header>

      <main className="history panel">
        {error && <p className="history-error">{error}</p>}

        {calls === null && !error && <p className="muted">Loading…</p>}

        {calls !== null && calls.length === 0 && !error && (
          <p className="muted">
            No calls yet — finish a session on the main page and it will appear here.
          </p>
        )}

        {calls !== null && calls.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Started</th>
                <th>Caller</th>
                <th>Outcome</th>
                <th>Duration</th>
                <th>Turns</th>
                <th>Avg response</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {calls.map((c) => (
                <CallRowView
                  key={c.callId}
                  call={c}
                  open={openId === c.callId}
                  detail={openId === c.callId ? detail : null}
                  onToggle={() => toggle(c.callId)}
                />
              ))}
            </tbody>
          </table>
        )}
      </main>
    </div>
  );
}

function CallRowView({
  call,
  open,
  detail,
  onToggle,
}: {
  call: CallRow;
  open: boolean;
  detail: CallSummary | null;
  onToggle: () => void;
}) {
  const dur = call.durationS != null ? `${Math.round(call.durationS)}s` : "—";
  const avg = call.avgResponseMs != null ? `${call.avgResponseMs} ms` : "—";
  return (
    <>
      <tr className={open ? "open" : ""} onClick={onToggle}>
        <td>{new Date(call.startedAt).toLocaleString()}</td>
        <td>
          {call.userName ?? <span className="muted">unidentified</span>}
          {call.verified && <span className="chip chip-ok">verified</span>}
        </td>
        <td>{call.outcome}</td>
        <td>{dur}</td>
        <td>{call.turns}</td>
        <td>{avg}</td>
        <td className="expander">{open ? "▾" : "▸"}</td>
      </tr>
      {open && (
        <tr className="detail-row">
          <td colSpan={7}>
            {detail === null ? (
              <span className="muted">Loading transcript…</span>
            ) : (
              <div className="row-detail">
                {detail.transcript.length === 0 && (
                  <p className="muted">No speech captured.</p>
                )}
                {detail.transcript.map((t, i) => (
                  <p className="tl" key={i}>
                    <b className={t.role === "user" ? "u" : "a"}>
                      {t.role === "user" ? "Caller" : "Ava"}:
                    </b>{" "}
                    {t.text}
                  </p>
                ))}
              </div>
            )}
          </td>
        </tr>
      )}
    </>
  );
}
