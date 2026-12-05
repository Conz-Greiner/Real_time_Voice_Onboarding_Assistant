/**
 * VoiceAgent - framework-agnostic client engine for the voice session.
 *
 * Owns:
 *  - the WebSocket lifecycle (connect / heartbeat / exponential-backoff
 *    reconnect with session resume),
 *  - microphone capture through the AudioWorklet (16 kHz PCM16 blocks),
 *  - assistant audio playback with gapless scheduling on a 24 kHz
 *    AudioContext,
 *  - barge-in (instant playback stop),
 *  - client-side latency measurement (playback delay per turn).
 *
 * The React layer (useVoiceAgent) only subscribes to events; no React types
 * are used here on purpose.
 */
"use client";

import type {
  AgentState,
  CallSummary,
  ClientControl,
  FlowInfo,
  MicMode,
  ServerEvent,
} from "./types";
import { wsUrl } from "./types";

type Handler = (payload: unknown) => void;

const SESSION_KEY = "ava.sessionId";
const MAX_RECONNECT = 5;

export class VoiceAgent {
  // ---------------------------------------------------------------- events
  private listeners = new Map<string, Set<Handler>>();

  on(event: string, cb: Handler): () => void {
    if (!this.listeners.has(event)) this.listeners.set(event, new Set());
    this.listeners.get(event)!.add(cb);
    return () => this.listeners.get(event)?.delete(cb);
  }

  private emit(event: string, payload?: unknown): void {
    this.listeners.get(event)?.forEach((cb) => cb(payload));
  }

  // ------------------------------------------------------------ connection
  private ws: WebSocket | null = null;
  private closedByUser = false;
  private reconnectAttempts = 0;
  private pingTimer: ReturnType<typeof setInterval> | null = null;
  private lastPong = 0;

  // ----------------------------------------------------------- audio input
  private micCtx: AudioContext | null = null;
  private micStream: MediaStream | null = null;
  private worklet: AudioWorkletNode | null = null;
  private sink: GainNode | null = null;
  private micEnabled = false;
  micLevel = 0;

  // ---------------------------------------------------------- audio output
  private playCtx: AudioContext | null = null;
  private gain: GainNode | null = null;
  private analyser: AnalyserNode | null = null;
  private analyserBuf: Float32Array | null = null;
  private nextStartTime = 0;
  private activeSources = new Set<AudioBufferSourceNode>();

  // ---------------------------------------------------------------- state
  status: "disconnected" | "connecting" | "ready" | "reconnecting" = "disconnected";
  agentState: AgentState = "idle";
  mode: MicMode = "auto";
  sessionId: string | null = null;
  private turnAudioStarted = false;
  private currentTurnId = 0;
  private disposed = false;

  // ------------------------------------------------------------------ start

  async start(mode: MicMode): Promise<void> {
    if (this.ws && this.status !== "disconnected") return;
    this.disposed = false;
    this.closedByUser = false;
    this.status = "connecting";
    this.emit("status", this.status);
    this.mode = mode;

    await this._initAudio();
    this._connect();
  }

  private async _initAudio(): Promise<void> {
    // --- capture side (default context rate, resampled in the worklet) ---
    if (!this.micStream) {
      this.micStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true, // keeps assistant audio out of the VAD
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
    }
    if (!this.micCtx) {
      this.micCtx = new AudioContext();
      await this.micCtx.audioWorklet.addModule("/worklets/pcm-recorder.js");
      this.worklet = new AudioWorkletNode(this.micCtx, "pcm-recorder", {
        numberOfInputs: 1,
        numberOfOutputs: 1,
        processorOptions: { targetRate: 16000 },
      });
      this.worklet.port.onmessage = (e: MessageEvent) => {
        const d = e.data as { type: string; pcm: ArrayBuffer; level: number };
        if (d.type !== "block") return;
        this.micLevel = d.level;
        this.emit("micLevel", d.level);
        if (this.micEnabled && this.ws?.readyState === WebSocket.OPEN) {
          this.ws.send(d.pcm);
        }
      };
      // The worklet must be pulled by the graph to be scheduled.
      this.sink = this.micCtx.createGain();
      this.sink.gain.value = 0;
      this.worklet.connect(this.sink);
      this.sink.connect(this.micCtx.destination);
      const src = this.micCtx.createMediaStreamSource(this.micStream);
      src.connect(this.worklet);
    }
    await this.micCtx.resume();

    // --- playback side (fixed 24 kHz to match Kokoro output) ---
    if (!this.playCtx) {
      this.playCtx = new AudioContext({ sampleRate: 24000, latencyHint: "interactive" });
      this.gain = this.playCtx.createGain();
      this.analyser = this.playCtx.createAnalyser();
      this.analyser.fftSize = 512;
      this.analyserBuf = new Float32Array(this.analyser.fftSize);
      this.gain.connect(this.analyser);
      this.analyser.connect(this.playCtx.destination);
    }
    await this.playCtx.resume();
    this.nextStartTime = 0;
  }

  // ------------------------------------------------------------ websocket

  private _connect(): void {
    const ws = new WebSocket(wsUrl());
    ws.binaryType = "arraybuffer";
    this.ws = ws;

    ws.onopen = () => {
      const resumeId =
        typeof window !== "undefined" ? window.sessionStorage.getItem(SESSION_KEY) : null;
      this._send({
        type: "session.begin",
        mode: this.mode,
        resumeId: resumeId || null,
      });
      this._startPing();
    };

    ws.onmessage = (ev: MessageEvent) => {
      if (ev.data instanceof ArrayBuffer) {
        this._handleAudio(ev.data);
        return;
      }
      let parsed: ServerEvent;
      try {
        parsed = JSON.parse(String(ev.data)) as ServerEvent;
      } catch {
        return;
      }
      this._handleEvent(parsed);
    };

    ws.onclose = () => {
      this._stopPing();
      if (this.closedByUser || this.disposed) {
        this.status = "disconnected";
        this.emit("status", this.status);
        return;
      }
      if (this.reconnectAttempts < MAX_RECONNECT) {
        this.reconnectAttempts += 1;
        this.status = "reconnecting";
        this.agentState = "reconnecting";
        this.emit("status", this.status);
        this.emit("agentState", this.agentState);
        const delay = 400 * Math.pow(2, this.reconnectAttempts - 1) + Math.random() * 250;
        setTimeout(() => {
          if (!this.closedByUser && !this.disposed) this._connect();
        }, delay);
      } else {
        this.status = "disconnected";
        this.agentState = "idle";
        this.emit("status", this.status);
        this.emit("agentState", this.agentState);
        this.emit("error", "Lost connection to the voice server.");
      }
    };

    ws.onerror = () => {
      /* onclose follows; nothing to do here */
    };
  }

  private _send(msg: ClientControl): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(msg));
  }

  private _startPing(): void {
    this._stopPing();
    this.lastPong = Date.now();
    this.pingTimer = setInterval(() => {
      if (Date.now() - this.lastPong > 15000) {
        this.ws?.close();
        return;
      }
      this._send({ type: "ping", t: Date.now() });
    }, 5000);
  }

  private _stopPing(): void {
    if (this.pingTimer) clearInterval(this.pingTimer);
    this.pingTimer = null;
  }

  // --------------------------------------------------------- server events

  private _handleEvent(ev: ServerEvent): void {
    switch (ev.type) {
      case "session.ready": {
        this.sessionId = ev.sessionId;
        this.mode = ev.mode;
        this.status = "ready";
        this.reconnectAttempts = 0;
        if (typeof window !== "undefined" && ev.sessionId) {
          window.sessionStorage.setItem(SESSION_KEY, ev.sessionId);
        }
        if (!ev.resumed) {
          this.turnAudioStarted = false;
          this.currentTurnId = 0;
        }
        this.emit("status", this.status);
        this.emit("session", ev);
        break;
      }
      case "state": {
        if (["idle", "listening", "processing", "speaking", "ended"].includes(ev.value)) {
          this.agentState = ev.value as AgentState;
          this.emit("agentState", this.agentState);
        }
        break;
      }
      case "user.transcript": {
        this.currentTurnId = ev.turnId;
        this.turnAudioStarted = false;
        this.emit("userTranscript", ev);
        break;
      }
      case "agent.sentence":
        this.emit("agent.sentence", ev);
        break;
      case "agent.turn.end":
        this.emit("agentTurnEnd", ev);
        break;
      case "metrics":
        this.emit("metrics", ev.metrics);
        break;
      case "tool.call":
        this.emit("toolCall", ev);
        break;
      case "barge_in":
        this._stopPlayback();
        this.emit("bargeIn", ev.turnId);
        break;
      case "flow.state": {
        const flow: FlowInfo = { stage: ev.stage, userName: ev.userName };
        this.emit("flow", flow);
        break;
      }
      case "call.summary":
        this._stopPlayback();
        this.emit("summary", ev.call as CallSummary);
        break;
      case "error":
        this.emit("error", ev.message);
        break;
      case "pong":
        this.lastPong = Date.now();
        break;
      case "mode.set":
        if (ev.ok && ev.mode) {
          this.mode = ev.mode;
          this.emit("mode", this.mode);
        } else if (!ev.ok) {
          this.emit("error", ev.reason || "Could not switch mode.");
        }
        break;
    }
  }

  // ------------------------------------------------------------- playback

  private _handleAudio(buf: ArrayBuffer): void {
    const ctx = this.playCtx;
    if (!ctx || !this.gain) return;

    const int16 = new Int16Array(buf);
    const floats = new Float32Array(int16.length);
    for (let i = 0; i < int16.length; i++) floats[i] = int16[i] / 32768.0;

    const audioBuf = ctx.createBuffer(1, floats.length, 24000);
    audioBuf.copyToChannel(floats, 0);

    const source = ctx.createBufferSource();
    source.buffer = audioBuf;
    source.connect(this.gain);

    const startAt = Math.max(ctx.currentTime + 0.012, this.nextStartTime);
    source.start(startAt);
    this.nextStartTime = startAt + audioBuf.duration;
    this.activeSources.add(source);
    source.onended = () => this.activeSources.delete(source);

    if (!this.turnAudioStarted) {
      this.turnAudioStarted = true;
      const playbackDelayMs = Math.max(0, (startAt - ctx.currentTime) * 1000);
      this._send({
        type: "metrics.client",
        turnId: this.currentTurnId,
        playbackDelayMs: Math.round(playbackDelayMs),
      });
      this.emit("playbackDelay", playbackDelayMs);
    }
  }

  private _stopPlayback(): void {
    this.activeSources.forEach((s) => {
      try {
        s.stop();
      } catch {
        /* already stopped */
      }
      s.disconnect();
    });
    this.activeSources.clear();
    this.nextStartTime = 0;
    this.turnAudioStarted = false;
  }

  /** Output RMS (0..1) for the visualizer; 0 when idle. */
  outputLevel(): number {
    if (!this.analyser || !this.analyserBuf) return 0;
    this.analyser.getFloatTimeDomainData(this.analyserBuf as Float32Array<ArrayBuffer>);
    let sum = 0;
    for (let i = 0; i < this.analyserBuf.length; i++) sum += this.analyserBuf[i] ** 2;
    return Math.sqrt(sum / this.analyserBuf.length);
  }

  // -------------------------------------------------------------- controls

  private _setMicEnabled(enabled: boolean): void {
    this.micEnabled = enabled;
    this.worklet?.port.postMessage({ type: "enable", enabled });
  }

  /** Begin streaming mic audio (auto mode: after session start / unmute). */
  activateMic(): void {
    this._setMicEnabled(true);
  }

  /** Stop streaming mic audio (auto-mode mute; does not close the session). */
  deactivateMic(): void {
    this._setMicEnabled(false);
  }

  setMode(mode: MicMode): void {
    this._send({ type: "mode.set", mode });
  }

  pttPress(): void {
    this._setMicEnabled(true);
    this._send({ type: "ptt.press" });
  }

  pttRelease(): void {
    this._send({ type: "ptt.release" });
    this._setMicEnabled(false);
  }

  /** Client-initiated barge-in (Interrupt button): stop audio, cancel turn. */
  interrupt(): void {
    this._stopPlayback();
    this._send({ type: "interrupt" });
  }

  endCall(): void {
    this._setMicEnabled(false);
    this._send({ type: "session.end" });
  }

  stop(): void {
    this.closedByUser = true;
    this._stopPing();
    this._stopPlayback();
    this._setMicEnabled(false);
    if (this.ws) {
      try {
        this.ws.close(1000);
      } catch {
        /* ignore */
      }
    }
    this.ws = null;
    this.status = "disconnected";
    this.agentState = "idle";
    this.emit("status", this.status);
    this.emit("agentState", this.agentState);
  }

  /** Full teardown (component unmount). */
  dispose(): void {
    this.disposed = true;
    this.stop();
    this.worklet?.disconnect();
    this.worklet = null;
    this.sink?.disconnect();
    this.sink = null;
    this.micStream?.getTracks().forEach((t) => t.stop());
    this.micStream = null;
    this.micCtx?.close().catch(() => undefined);
    this.micCtx = null;
    this.playCtx?.close().catch(() => undefined);
    this.playCtx = null;
    this.listeners.clear();
  }

  get micActive(): boolean {
    return this.micEnabled;
  }
}
