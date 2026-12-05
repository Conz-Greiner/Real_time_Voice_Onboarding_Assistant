/**
 * AudioWorklet recorder: microphone -> 16 kHz mono PCM16 -> 100 ms blocks.
 *
 * Why an AudioWorklet and not MediaRecorder:
 *  - MediaRecorder emits compressed webm/opus blobs that would have to be
 *    decoded server-side (adds 100-300 ms and container parsing pain).
 *  - The worklet gives us raw floats at the context rate, which we resample
 *    with a linear interpolator to exactly 16 kHz and ship as PCM16 frames -
 *    zero server-side audio processing before the VAD.
 *
 * Enable/disable is controlled from the main thread via port messages so the
 * mic stream and AudioContext stay alive across push-to-talk presses
 * (getUserMedia is too slow to call per press).
 */
class PcmRecorderProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super();
    const opts = (options && options.processorOptions) || {};
    this.targetRate = opts.targetRate || 16000;
    this.blockSamples = Math.round(this.targetRate * 0.1); // 100 ms blocks
    this.block = new Float32Array(this.blockSamples);
    this.blockPos = 0;
    this.enabled = false;

    // Linear resampler state (any context rate -> target rate).
    this.ratio = sampleRate / this.targetRate;
    this.pos = 0; // fractional cursor into this.src
    this.src = [];

    this.port.onmessage = (e) => {
      if (!e.data) return;
      if (e.data.type === "enable") this.enabled = !!e.data.enabled;
    };
  }

  process(inputs) {
    const input = inputs[0];
    const ch = input && input[0];
    if (!ch) return true;

    if (!this.enabled) {
      this.src.length = 0;
      this.pos = 0;
      this.blockPos = 0;
      return true;
    }

    this.src.push(...ch);

    // Emit every target-rate sample that has both interpolation neighbors.
    const n = this.src.length;
    while (this.pos < n - 1) {
      const i = Math.floor(this.pos);
      const f = this.pos - i;
      const y = this.src[i] * (1 - f) + this.src[i + 1] * f;
      this._append(y);
      this.pos += this.ratio;
    }

    // Drop consumed samples.
    const drop = Math.floor(this.pos);
    if (drop > 0) {
      this.src.splice(0, drop);
      this.pos -= drop;
    }
    return true;
  }

  _append(sample) {
    this.block[this.blockPos++] = sample;
    if (this.blockPos === this.blockSamples) {
      let sum = 0;
      for (let i = 0; i < this.blockPos; i++) sum += this.block[i] * this.block[i];
      const level = Math.sqrt(sum / this.blockPos);

      const pcm = new Int16Array(this.blockSamples);
      for (let i = 0; i < this.blockPos; i++) {
        const v = Math.max(-1, Math.min(1, this.block[i]));
        pcm[i] = Math.max(-32768, Math.min(32767, Math.round(v * 32767)));
      }
      this.port.postMessage(
        { type: "block", pcm: pcm.buffer, level: level },
        [pcm.buffer]
      );
      this.blockPos = 0;
    }
  }
}

registerProcessor("pcm-recorder", PcmRecorderProcessor);
