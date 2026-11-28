const MIME_CANDIDATES = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"];

export class VoicePlayer {
  constructor() {
    this.ctx = null;
    this.activeSources = [];
    this.activeAudio = null;
    this.waiters = new Set();
  }

  async ensureContext() {
    if (!this.ctx) {
      this.ctx = new AudioContext();
    }
    if (this.ctx.state === "suspended") {
      await this.ctx.resume();
    }
    return this.ctx;
  }

  prime() {
    void this.ensureContext().catch(() => undefined);
  }

  stop() {
    for (const source of this.activeSources) {
      try {
        source.stop();
      } catch {
        // Ignore already stopped sources.
      }
    }
    this.activeSources = [];

    if (this.activeAudio) {
      const { audio, url, done } = this.activeAudio;
      this.activeAudio = null;
      audio.pause();
      audio.src = "";
      URL.revokeObjectURL(url);
      done();
    }

    for (const resolve of this.waiters) {
      resolve();
    }
    this.waiters.clear();
  }

  async playBase64Wav(wavB64) {
    const ctx = await this.ensureContext();
    const binary = atob(wavB64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) {
      bytes[i] = binary.charCodeAt(i);
    }
    const buffer = await ctx.decodeAudioData(bytes.buffer.slice(0));
    this.stop();

    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(ctx.destination);
    source.start();
    this.activeSources.push(source);

    await new Promise((resolve) => {
      const finish = () => {
        this.waiters.delete(finish);
        this.activeSources = this.activeSources.filter((item) => item !== source);
        resolve();
      };
      this.waiters.add(finish);
      source.addEventListener("ended", finish, { once: true });
    });
  }

  async playBlob(blob) {
    this.stop();
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);

    await new Promise((resolve, reject) => {
      let settled = false;
      const cleanup = () => {
        if (this.activeAudio?.audio === audio) {
          this.activeAudio = null;
        }
        URL.revokeObjectURL(url);
      };
      const done = () => {
        if (settled) return;
        settled = true;
        cleanup();
        resolve();
      };
      this.activeAudio = { audio, url, done };
      audio.addEventListener("ended", done, { once: true });
      audio.addEventListener(
        "error",
        () => {
          if (settled) return;
          settled = true;
          cleanup();
          reject(new Error("Audio playback failed"));
        },
        { once: true },
      );
      audio.play().catch((err) => {
        if (settled) return;
        settled = true;
        cleanup();
        reject(err);
      });
    });
  }
}

export class MicRecorder {
  constructor({ onStart, onRecorded, onError, onStateChange }) {
    this.onStart = onStart;
    this.onRecorded = onRecorded;
    this.onError = onError;
    this.onStateChange = onStateChange;
    this.recording = false;
    this.requested = false;
    this.recorder = null;
    this.stream = null;
    this.chunks = [];
    this.startedAt = 0;
    this.timer = null;
  }

  async start() {
    if (this.requested || this.recording) return;
    this.requested = true;
    try {
      this.onStart?.();
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!this.requested) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      const mimeType = MIME_CANDIDATES.find((c) => MediaRecorder.isTypeSupported(c));
      const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
      this.stream = stream;
      this.recorder = recorder;
      this.chunks = [];
      recorder.addEventListener("dataavailable", (ev) => {
        if (ev.data.size > 0) this.chunks.push(ev.data);
      });
      recorder.addEventListener("stop", () => {
        const durationMs = performance.now() - this.startedAt;
        const blob = new Blob(this.chunks, {
          type: recorder.mimeType || mimeType || "audio/webm",
        });
        this.cleanup();
        if (durationMs < 300) {
          this.onError?.("Hold the microphone a little longer.");
          return;
        }
        void this.onRecorded?.(blob);
      });
      this.startedAt = performance.now();
      this.recording = true;
      this.onStateChange?.(true);
      recorder.start();
      this.timer = window.setTimeout(() => this.stop(), 15_000);
    } catch (err) {
      this.cleanup();
      const msg =
        err instanceof Error && err.name === "NotAllowedError"
          ? "Microphone permission is required for voice questions."
          : err instanceof Error
            ? err.message
            : "Could not start the microphone.";
      this.onError?.(msg);
    }
  }

  stop() {
    this.requested = false;
    if (this.timer !== null) {
      window.clearTimeout(this.timer);
      this.timer = null;
    }
    if (this.recorder && this.recorder.state !== "inactive") {
      this.recorder.stop();
    }
  }

  cleanup() {
    this.requested = false;
    this.recording = false;
    this.onStateChange?.(false);
    if (this.timer !== null) {
      window.clearTimeout(this.timer);
      this.timer = null;
    }
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    this.recorder = null;
  }
}
