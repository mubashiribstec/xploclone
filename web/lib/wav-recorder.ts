// Microphone -> lossless 16-bit WAV, in the browser (Record page, 2026-12-03).
//
// Why not MediaRecorder: it produces Opus/AAC (lossy). Voice data for
// cloning and a later fine-tune should be lossless, so raw samples are
// captured with an AudioWorklet and written as WAV here.
//
// Browser "voice processing" is switched OFF: echo cancellation, noise
// suppression and automatic gain change the voice (gating, pumping, a
// telephone-like timbre) and would be cloned along with it.
//
// getUserMedia only exists in a secure context (https://, or localhost).
// Over plain http://<LAN-IP> the browser hides the microphone entirely —
// see micUnavailableReason().

const WORKLET = `
class XcCapture extends AudioWorkletProcessor {
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch) this.port.postMessage(ch.slice(0));
    return true;
  }
}
registerProcessor("xc-capture", XcCapture);
`;

export function micUnavailableReason(): string | null {
  if (typeof window === "undefined") return null;
  if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
    return "insecure";
  }
  return null;
}

export type Level = { rms: number; peak: number; clipped: boolean };

export class WavRecorder {
  private ctx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private node: AudioWorkletNode | null = null;
  private source: MediaStreamAudioSourceNode | null = null;
  private chunks: Float32Array[] = [];
  private recording = false;
  onLevel: ((l: Level) => void) | null = null;

  get sampleRate(): number {
    return this.ctx?.sampleRate ?? 48000;
  }

  /** Ask for the microphone once; keeps it open for the session. */
  async open(): Promise<void> {
    if (this.ctx) return;
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: false,
        noiseSuppression: false,
        autoGainControl: false,
      },
    });
    this.ctx = new AudioContext({ sampleRate: 48000 });
    const url = URL.createObjectURL(new Blob([WORKLET], { type: "application/javascript" }));
    try {
      await this.ctx.audioWorklet.addModule(url);
    } finally {
      URL.revokeObjectURL(url);
    }
    this.source = this.ctx.createMediaStreamSource(this.stream);
    this.node = new AudioWorkletNode(this.ctx, "xc-capture");
    this.node.port.onmessage = (e: MessageEvent<Float32Array>) => {
      const block = e.data;
      if (this.recording) this.chunks.push(block);
      if (this.onLevel) {
        let sum = 0;
        let peak = 0;
        for (let i = 0; i < block.length; i++) {
          const a = Math.abs(block[i]);
          sum += a * a;
          if (a > peak) peak = a;
        }
        this.onLevel({ rms: Math.sqrt(sum / block.length), peak, clipped: peak >= 0.99 });
      }
    };
    this.source.connect(this.node);
    // Not connected to the speakers: no feedback, nothing audible.
  }

  get isOpen(): boolean {
    return this.ctx !== null;
  }

  async start(): Promise<void> {
    await this.open();
    if (this.ctx?.state === "suspended") await this.ctx.resume();
    this.chunks = [];
    this.recording = true;
  }

  /** Stop and return the take as a 16-bit mono WAV, plus its length. */
  stop(): { wav: Blob; seconds: number } {
    this.recording = false;
    const total = this.chunks.reduce((n, c) => n + c.length, 0);
    const samples = new Float32Array(total);
    let off = 0;
    for (const c of this.chunks) {
      samples.set(c, off);
      off += c.length;
    }
    this.chunks = [];
    return { wav: encodeWav(samples, this.sampleRate), seconds: total / this.sampleRate };
  }

  close(): void {
    this.recording = false;
    this.node?.disconnect();
    this.source?.disconnect();
    this.stream?.getTracks().forEach((t) => t.stop());
    void this.ctx?.close();
    this.ctx = null;
    this.stream = null;
    this.node = null;
    this.source = null;
  }
}

export function encodeWav(samples: Float32Array, sampleRate: number): Blob {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const v = new DataView(buffer);
  const str = (o: number, s: string) => {
    for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i));
  };
  str(0, "RIFF");
  v.setUint32(4, 36 + samples.length * 2, true);
  str(8, "WAVE");
  str(12, "fmt ");
  v.setUint32(16, 16, true);
  v.setUint16(20, 1, true); // PCM
  v.setUint16(22, 1, true); // mono
  v.setUint32(24, sampleRate, true);
  v.setUint32(28, sampleRate * 2, true);
  v.setUint16(32, 2, true);
  v.setUint16(34, 16, true);
  str(36, "data");
  v.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const x = Math.max(-1, Math.min(1, samples[i]));
    v.setInt16(44 + i * 2, x < 0 ? x * 0x8000 : x * 0x7fff, true);
  }
  return new Blob([buffer], { type: "audio/wav" });
}
