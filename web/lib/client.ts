// Browser-side helpers shared by the pages: types, error texts, formatting.

export type Variant = "en-us" | "en-gb" | "ur";
export type Voice = {
  voice_id: string;
  language: string;
  accent: string;
  engine: string;
  status: "loaded" | "unavailable" | "needs_consent";
  reason?: string | null;
  variant: Variant;
  person: string;
  label: string;
  description: string;
  owner: string;
  builtin?: boolean;
  mine?: boolean;
  can_delete?: boolean;
};

export const isUrdu = (v?: Voice) => v?.variant === "ur";
export const voiceTitle = (v: Voice) => (v.person ? `${v.person} — ${v.label}` : v.label);

/** One plain-language state per voice, used by every page. */
export function voiceState(v: Voice): { ready: boolean; tone: "green" | "amber" | "grey"; text: string } {
  if (v.status === "loaded") return { ready: true, tone: "green", text: "Ready" };
  if (v.status === "needs_consent") return { ready: false, tone: "amber", text: "Needs consent" };
  if (v.reason === "urdu_not_installed") return { ready: false, tone: "grey", text: "Engine not installed" };
  if (v.reason === "no_recording") return { ready: false, tone: "amber", text: "No recording yet" };
  if (v.reason?.endsWith("loading")) return { ready: false, tone: "amber", text: "Engine loading" };
  return { ready: false, tone: "amber", text: "Engine not ready" };
}

/** Can speak, or will by itself in a moment (its engine is still loading). */
export const voiceSoon = (v: Voice) => v.status === "loaded" || Boolean(v.reason?.endsWith("loading"));

/** The message of a failed answer, in words (the API sends {detail:{message}}). */
export async function readError(res: Response): Promise<string> {
  const d = await res.json().catch(() => null);
  const detail = d?.detail;
  if (typeof detail === "string") return detail;
  if (typeof detail?.message === "string") return detail.message;
  if (Array.isArray(detail) && detail[0]?.msg) return String(detail[0].msg);
  return `The server refused this (HTTP ${res.status}).`;
}

export async function postJson(url: string, body: unknown, method = "POST"): Promise<Response> {
  return fetch(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

export function newJobId(): string {
  // crypto.getRandomValues also works on plain http (randomUUID does not).
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (x) => x.toString(16).padStart(2, "0")).join("");
}

export function clock(s: number): string {
  const v = Math.max(0, Math.round(s));
  const m = Math.floor(v / 60);
  return m < 60 ? `${m}:${String(v % 60).padStart(2, "0")}` : `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")}:${String(v % 60).padStart(2, "0")}`;
}

/** "8 s", "3 min 05 s", "1 h 12 min". */
export function duration(s: number | null | undefined): string {
  if (s === null || s === undefined || !Number.isFinite(s)) return "—";
  const v = Math.max(0, Math.round(s));
  if (v < 60) return `${v} s`;
  const m = Math.floor(v / 60);
  return m < 60 ? `${m} min ${String(v % 60).padStart(2, "0")} s` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

export function when(epochS: number): string {
  const d = new Date(epochS * 1000);
  const days = Math.floor((new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 86_400_000);
  const time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return days === 0 ? `Today ${time}` : days === 1 ? `Yesterday ${time}` : d.toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });
}

/** A WAV header around raw 24 kHz mono PCM16 (the streamed sentences). */
export function wavFromPcm16(pcm: Uint8Array, sampleRate = 24000): Blob {
  const h = new DataView(new ArrayBuffer(44));
  const str = (o: number, t: string) => [...t].forEach((c, i) => h.setUint8(o + i, c.charCodeAt(0)));
  str(0, "RIFF"); h.setUint32(4, 36 + pcm.length, true); str(8, "WAVE"); str(12, "fmt ");
  h.setUint32(16, 16, true); h.setUint16(20, 1, true); h.setUint16(22, 1, true);
  h.setUint32(24, sampleRate, true); h.setUint32(28, sampleRate * 2, true);
  h.setUint16(32, 2, true); h.setUint16(34, 16, true); str(36, "data"); h.setUint32(40, pcm.length, true);
  return new Blob([h.buffer, pcm as BlobPart], { type: "audio/wav" });
}

export const store = {
  get<T>(key: string, fallback: T): T {
    try {
      const v = localStorage.getItem(key);
      return v === null ? fallback : (JSON.parse(v) as T);
    } catch {
      return fallback;
    }
  },
  set(key: string, value: unknown): void {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch {
      // Storage full or private mode: only a convenience is lost.
    }
  },
  remove(key: string): void {
    try {
      localStorage.removeItem(key);
    } catch {}
  },
};
