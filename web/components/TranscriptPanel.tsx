"use client";

/** Live transcript: user/agent bubbles, tool-call chips, auto-scroll. */
import { useEffect, useRef } from "react";
import type { TranscriptItem } from "@/lib/useVoiceAgent";
import type { FlowInfo } from "@/lib/types";

const STAGE_LABEL: Record<string, string> = {
  greeting: "Greeting",
  identity: "Verifying identity",
  verified: "Identity verified",
  service: "Account details",
  escalated: "Escalated",
  ended: "Ended",
};

const TOOL_LABEL: Record<string, string> = {
  lookup_user: "Looked up user",
  get_account_info: "Fetched account info",
  escalate_to_human: "Escalated to human agent",
  end_call: "Ended the call",
};

export default function TranscriptPanel({
  items,
  flow,
}: {
  items: TranscriptItem[];
  flow: FlowInfo | null;
}) {
  const boxRef = useRef<HTMLDivElement | null>(null);
  const nearBottom = useRef(true);

  // Keep the view pinned to the newest message unless the user scrolled up.
  useEffect(() => {
    const box = boxRef.current;
    if (box && nearBottom.current) box.scrollTop = box.scrollHeight;
  }, [items]);

  const onScroll = () => {
    const box = boxRef.current;
    if (!box) return;
    nearBottom.current = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  };

  const stage = flow ? STAGE_LABEL[flow.stage] ?? flow.stage : null;

  return (
    <section className="transcript panel">
      <div className="transcript-head">
        <h3>Transcript</h3>
        {stage && (
          <span className="chip stage-chip">
            {stage}
            {flow?.userName ? ` · ${flow.userName}` : ""}
          </span>
        )}
      </div>

      <div className="transcript-body" ref={boxRef} onScroll={onScroll}>
        {items.length === 0 ? (
          <div className="transcript-hint">
            <p>Say something like:</p>
            <blockquote>“Hi, I&apos;m John Doe — what&apos;s my balance?”</blockquote>
            <p className="muted">
              Sample users: John Doe · Sarah Chen · Marcus Webb
            </p>
          </div>
        ) : (
          items.map((item) => {
            if (item.role === "tool") {
              return (
                <div className="row-tool" key={item.key}>
                  <span className="tool-chip">
                    <i>⚙</i> {TOOL_LABEL[item.toolName ?? ""] ?? `Tool: ${item.toolName}`}
                  </span>
                </div>
              );
            }
            const isUser = item.role === "user";
            return (
              <div className={`row ${isUser ? "row-user" : "row-agent"}`} key={item.key}>
                <div className={`bubble ${isUser ? "bubble-user" : "bubble-agent"}`}>
                  {item.text || (item.done ? "" : "…")}
                  {!item.done && !isUser && item.text && <span className="caret" />}
                  {item.interrupted && <span className="tag-interrupted">interrupted</span>}
                </div>
              </div>
            );
          })
        )}
      </div>
    </section>
  );
}
