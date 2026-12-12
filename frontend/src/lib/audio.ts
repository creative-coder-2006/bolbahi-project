// Microphone capture -> 16 kHz mono Int16 PCM chunks (~100 ms) via an AudioWorklet.
const WORKLET = `
class Down extends AudioWorkletProcessor {
  constructor(){ super(); this.ratio = sampleRate / 16000; this.buf = []; this.acc = 0; }
  process(inputs){
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      this.acc += 1;
      if (this.acc >= this.ratio) { this.acc -= this.ratio; this.buf.push(ch[i]); }
    }
    if (this.buf.length >= 1600) {
      const out = new Int16Array(this.buf.length);
      let peak = 0;
      for (let i = 0; i < this.buf.length; i++) {
        const s = Math.max(-1, Math.min(1, this.buf[i]));
        out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
        peak = Math.max(peak, Math.abs(s));
      }
      this.port.postMessage({ pcm: out.buffer, peak }, [out.buffer]);
      this.buf = [];
    }
    return true;
  }
}
registerProcessor('down16k', Down);
`;

export class Mic {
  private ctx?: AudioContext;
  private node?: AudioWorkletNode;
  private stream?: MediaStream;
  onChunk: (pcm: ArrayBuffer, peak: number) => void = () => {};

  async start() {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    this.ctx = new AudioContext();
    const url = URL.createObjectURL(new Blob([WORKLET], { type: "application/javascript" }));
    await this.ctx.audioWorklet.addModule(url);
    const src = this.ctx.createMediaStreamSource(this.stream);
    this.node = new AudioWorkletNode(this.ctx, "down16k");
    this.node.port.onmessage = (e) => this.onChunk(e.data.pcm, e.data.peak);
    src.connect(this.node);
  }

  async stop() {
    this.node?.disconnect();
    this.stream?.getTracks().forEach((t) => t.stop());
    await this.ctx?.close().catch(() => {});
    this.ctx = undefined;
  }
}

let current: HTMLAudioElement | null = null;
export function play(b64: string, mime: string, onEnd: () => void): () => void {
  current?.pause();
  const a = new Audio(`data:${mime};base64,${b64}`);
  current = a;
  a.onended = onEnd;
  a.onerror = onEnd;
  a.play().catch(onEnd);
  return () => { a.pause(); onEnd(); };
}
export function stopPlayback() { current?.pause(); current = null; }

/** Plays one audio blob; resolves when it ends or is stopped (stopPlayback). */
export function playBlob(blob: Blob): Promise<void> {
  return new Promise((resolve) => {
    current?.pause();
    const url = URL.createObjectURL(blob);
    const a = new Audio(url);
    current = a;
    const done = () => { URL.revokeObjectURL(url); resolve(); };
    a.onended = done; a.onerror = done; a.onpause = done;
    a.play().catch(done);
  });
}
