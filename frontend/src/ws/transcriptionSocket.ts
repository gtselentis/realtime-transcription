import { parseServerMessage } from "./protocol";
import type { ClientMessage, ServerMessage } from "./protocol";

export type ConnectionStatus = "connecting" | "open" | "closed" | "error";

export interface TranscriptionSocketOptions {
  url: string;
  onMessage: (message: ServerMessage) => void;
  onStatusChange: (status: ConnectionStatus) => void;
  /** Once the browser's outbound buffer backs up past this, new audio chunks are dropped rather than queued. */
  maxBufferedBytes?: number;
}

/**
 * Thin WebSocket wrapper: binary frames out (audio), JSON text frames in
 * (transcript/control). No automatic reconnect - a dropped connection means
 * a lost Transcribe session on the backend (it can't be resumed transparently),
 * so reconnecting silently would produce a confusing half-working UI. Instead
 * this surfaces the disconnect as a status change and lets the caller decide
 * to restart the whole capture+socket pipeline explicitly.
 */
export class TranscriptionSocket {
  private ws: WebSocket | null = null;
  private readonly url: string;
  private readonly onMessage: (message: ServerMessage) => void;
  private readonly onStatusChange: (status: ConnectionStatus) => void;
  private readonly maxBufferedBytes: number;
  private closedByCaller = false;

  constructor(options: TranscriptionSocketOptions) {
    this.url = options.url;
    this.onMessage = options.onMessage;
    this.onStatusChange = options.onStatusChange;
    this.maxBufferedBytes = options.maxBufferedBytes ?? 64 * 1024;
  }

  connect(): Promise<void> {
    this.closedByCaller = false;
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(this.url);
      ws.binaryType = "arraybuffer";
      this.ws = ws;
      this.onStatusChange("connecting");

      ws.onopen = () => {
        this.onStatusChange("open");
        resolve();
      };

      ws.onmessage = (event: MessageEvent) => {
        if (typeof event.data !== "string") return; // server only ever sends JSON text frames
        const message = parseServerMessage(event.data);
        if (message) {
          this.onMessage(message);
        }
      };

      ws.onerror = () => {
        this.onStatusChange("error");
        reject(new Error("WebSocket connection error"));
      };

      ws.onclose = () => {
        if (!this.closedByCaller) {
          this.onStatusChange("closed");
        }
      };
    });
  }

  sendControl(message: ClientMessage): void {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(message));
    }
  }

  /**
   * Sends raw PCM audio as a binary frame. Drops the chunk if the outbound
   * buffer is already backed up past maxBufferedBytes - stale audio is worse
   * than a brief gap, and an unbounded queue would just grow latency forever.
   */
  sendAudio(chunk: ArrayBuffer): void {
    const ws = this.ws;
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    if (ws.bufferedAmount > this.maxBufferedBytes) return;
    ws.send(chunk);
  }

  close(): void {
    this.closedByCaller = true;
    this.ws?.close();
    this.ws = null;
  }
}
