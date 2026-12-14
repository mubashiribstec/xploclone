"use client";

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Badge } from "@/components/ui";
import JobProgress, { type JobStatus } from "@/components/JobProgress";
import { type EngineInfo, engineName, enginesFor, langOf, stateText, takesPresets } from "@/components/engines";

type Voice = {
  voice_id: string;
  language: string;
  accent: string;
  engine: string;
  status: "loaded" | "unavailable" | "needs_consent";
  variant?: string;
  person?: string;
  label?: string;
  description: string;
  reason?: string | null;
};

type HistoryEntry = {
  text: string;
  voice_id: string;
  preset: string;
  chars: number;
  latency_ms: string;
  at: string;
  status?: "done" | "cancelled" | "error";
  engine?: string;
};

type CompareResult = { engine: string; url: string; latency: string; watermark: string };

// The running job survives a page reload (2026-12-07): its id and what it
// was for are kept here, and the page resumes polling it.
const ACTIVE_KEY = "xploclone-active-job-v1";
const STREAM_KEY = "xploclone-play-while-generating-v1";

// A WAV header around raw 24 kHz mono PCM16 (the streamed sentences).
function wavFromPcm16(pcm: Uint8Array, sampleRate = 24000): Blob {
  const h = new DataView(new ArrayBuffer(44));
  const str = (o: number, t: string) => [...t].forEach((c, i) => h.setUint8(o + i, c.charCodeAt(0)));
  str(0, "RIFF"); h.setUint32(4, 36 + pcm.length, true); str(8, "WAVE"); str(12, "fmt ");
  h.setUint32(16, 16, true); h.setUint16(20, 1, true); h.setUint16(22, 1, true);
  h.setUint32(24, sampleRate, true); h.setUint32(28, sampleRate * 2, true);
  h.setUint16(32, 2, true); h.setUint16(34, 16, true); str(36, "data"); h.setUint32(40, pcm.length, true);
  return new Blob([h.buffer, pcm as BlobPart], { type: "audio/wav" });
}

function newJobId(): string {
  // crypto.getRandomValues also works on plain http (randomUUID does not).
  const b = new Uint8Array(16);
  crypto.getRandomValues(b);
  return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
}

const TEST_EN = "Hello, thank you for speaking with me today.";
const TEST_UR = "السلام علیکم۔";

const HISTORY_KEY = "xploclone-history-v1";
const MAX_HISTORY = 50;
const MAX_CHARS = 5000;

// A voice id from the API: <name>-<en-us|en-gb|ur> (api/voices.py).
const VOICE_ID_RE = /^[a-z][a-z0-9]{1,23}-(en-us|en-gb|ur)$/;

function voiceTitle(v: Voice): string {
  const label =
    v.label ?? (v.language === "en-US" ? "English (US)" : v.language === "en-GB" ? "English (British)" : "Urdu (experimental)");
  return v.person ? `${v.person} — ${label}` : label;
}

const SAMPLES: { id: string; label: string; text: string }[] = [
  {
    id: "urdu",
    label: "Urdu greeting",
    text: "السلام علیکم۔ آپ سے بات کر کے بہت خوشی ہوئی۔ کیا آپ کل صبح 10 بجے فارغ ہیں؟",
  },
  {
    id: "greeting",
    label: "Greeting",
    text: "Hello, thank you for speaking with me today. I hope you are doing well, and I am glad we could find a time to talk.",
  },
  {
    id: "recruitment",
    label: "Recruitment call",
    text: "Hi, this is Mubashir calling about the care assistant role in Kingsbury. The shift is Monday to Friday, nine to five, and the pay is fourteen pounds fifty per hour. Would you like me to book you in for an interview this week?",
  },
  {
    id: "longform",
    label: "Long-form test",
    text: "Good morning. Today I want to talk about how we prepare for a job interview. First, read the job description carefully, and write down three examples from your own work that match it. Second, practise saying them out loud, slowly, in short sentences. And third, arrive early, dress smartly, and bring a printed copy of your CV.",
  },
];

// Human-voice presets (api/prosody.py). Natural is the recommended
// starting point — the skill's flat-voice fix (exaggeration 0.7,
// CFG 0.3). Turbo 0.1.7 ignores exaggeration/CFG, so the audible
// variation comes from temperature/top_p — the UI says so instead of
// implying otherwise.
const PRESETS = [
  { id: "natural", label: "Natural", hint: "Most human variation — recommended" },
  { id: "warm", label: "Warm", hint: "Softer, friendlier" },
  { id: "firm", label: "Firm", hint: "Steadier, more formal" },
  { id: "default", label: "Default", hint: "Balanced" },
] as const;
type PresetId = (typeof PRESETS)[number]["id"];

type Knobs = { exaggeration: number; cfgWeight: number; temperature: number; topP: number; repetitionPenalty: number };
const PRESET_DEFAULTS: Record<PresetId, Knobs> = {
  natural: { exaggeration: 0.7, cfgWeight: 0.3, temperature: 0.9, topP: 0.95, repetitionPenalty: 1.2 },
  warm: { exaggeration: 0.6, cfgWeight: 0.4, temperature: 0.85, topP: 0.95, repetitionPenalty: 1.2 },
  firm: { exaggeration: 0.4, cfgWeight: 0.6, temperature: 0.75, topP: 0.9, repetitionPenalty: 1.3 },
  default: { exaggeration: 0.5, cfgWeight: 0.5, temperature: 0.8, topP: 0.95, repetitionPenalty: 1.2 },
};

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

function GenerateInner() {
  const searchParams = useSearchParams();
  const [voices, setVoices] = useState<Voice[]>([]);
  const [voicesState, setVoicesState] = useState<"loading" | "ok" | "error">("loading");
  const [voiceId, setVoiceId] = useState("mubashir-en-gb");
  const [preset, setPreset] = useState<PresetId>("natural");
  const [knobs, setKnobs] = useState<Knobs>(PRESET_DEFAULTS.natural);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [text, setText] = useState("Hello, thank you for speaking with me today.");
  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const [audioMeta, setAudioMeta] = useState<{
    size: number;
    latency: string;
    preset: string;
    watermark: string;
    take: number;
    cache: string;
    libraryId: string;
  } | null>(null);
  // Rating of the current result (-1 / 0 / +1), saved with it in the Library.
  const [rating, setRating] = useState(0);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [history, setHistory] = useState<HistoryEntry[]>([]);
  const [busy, setBusy] = useState(false);
  // Play while it generates (2026-12-14, audit P2-11): English only — Urdu is
  // one sentence, so there is nothing to play early. A reload stops a
  // streamed generation (the stream is the job's only listener).
  const [streamPlay, setStreamPlay] = useState(true);
  useEffect(() => {
    try {
      const v = localStorage.getItem(STREAM_KEY);
      if (v !== null) setStreamPlay(v === "1");
    } catch {}
  }, []);
  const audioCtxRef = useRef<AudioContext | null>(null);
  // Job tracking (2026-12-07): progress, Cancel, resume after a reload.
  const [jobId, setJobId] = useState<string | null>(null);
  const [job, setJob] = useState<JobStatus | null>(null);
  const [polling, setPolling] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const resumedRef = useRef(false);
  const expectedTotalRef = useRef<number | null>(null);
  const [toast, setToast] = useState("");
  const [confirmClear, setConfirmClear] = useState(false);
  const [copiedText, setCopiedText] = useState(false);
  const topRef = useRef<HTMLDivElement>(null);
  // True once the owner picked a voice (click, ?voice=, history). Until
  // then, a pre-selected voice that is unavailable is swapped for the
  // first ready one — otherwise a fresh install with only the US clip
  // opened on the unavailable British voice with Generate disabled.
  const voiceChosenRef = useRef(false);
  // Seconds since Generate was clicked: on a CPU a request can run for
  // minutes (Urdu especially), and a frozen button looked like a hang.
  // Engines (2026-12-07): "" = the language's default engine. One job, one
  // engine; Compare runs the same text on two engines, one after the other.
  const [engines, setEngines] = useState<EngineInfo[]>([]);
  const [engine, setEngine] = useState("");
  const [compare, setCompare] = useState(false);
  const [compareEngine, setCompareEngine] = useState("");
  const [compareResults, setCompareResults] = useState<CompareResult[]>([]);
  const compareRef = useRef(false);
  const [lastFailedEngine, setLastFailedEngine] = useState<string | null>(null);
  useEffect(() => {
    void (async () => {
      try {
        const r = await fetch("/api/engines", { cache: "no-store" });
        if (r.ok) setEngines(((await r.json()).engines ?? []) as EngineInfo[]);
      } catch {}
    })();
  }, []);

  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    if (!busy) return;
    setElapsed(0);
    const started = Date.now();
    const id = window.setInterval(() => setElapsed(Math.floor((Date.now() - started) / 1000)), 1000);
    return () => window.clearInterval(id);
  }, [busy]);

  const loadVoices = useCallback(async () => {
    setVoicesState("loading");
    setError("");
    try {
      const res = await fetch("/api/voices");
      if (!res.ok) throw new Error(`API returned ${res.status}`);
      const d = await res.json();
      const list = (d.voices ?? []) as Voice[];
      setVoices(list);
      setVoicesState("ok");
      if (!voiceChosenRef.current) {
        const ready = list.find((v) => v.status === "loaded");
        setVoiceId((current) =>
          list.find((v) => v.voice_id === current)?.status === "loaded" || !ready
            ? current
            : ready.voice_id,
        );
      }
    } catch {
      setVoices([]);
      setVoicesState("error");
      setError("Could not reach the API. Voice status is unknown — check the Health page, then retry.");
    }
  }, []);

  useEffect(() => {
    void loadVoices();
    try {
      const saved = JSON.parse(localStorage.getItem(HISTORY_KEY) ?? "[]") as HistoryEntry[];
      setHistory(Array.isArray(saved) ? saved.slice(0, MAX_HISTORY) : []);
    } catch {
      setHistory([]);
    }
  }, [loadVoices]);

  // Voices page links here with ?voice=<voice id> to pre-select a voice.
  useEffect(() => {
    const v = searchParams.get("voice");
    if (v && VOICE_ID_RE.test(v)) {
      voiceChosenRef.current = true;
      setVoiceId(v);
    }
  }, [searchParams]);

  function showToast(msg: string) {
    setToast(msg);
    window.setTimeout(() => setToast(""), 2500);
  }

  function pickPreset(id: PresetId) {
    setPreset(id);
    setKnobs(PRESET_DEFAULTS[id]);
  }

  const isCustom =
    knobs.exaggeration !== PRESET_DEFAULTS[preset].exaggeration ||
    knobs.cfgWeight !== PRESET_DEFAULTS[preset].cfgWeight ||
    knobs.temperature !== PRESET_DEFAULTS[preset].temperature ||
    knobs.topP !== PRESET_DEFAULTS[preset].topP ||
    knobs.repetitionPenalty !== PRESET_DEFAULTS[preset].repetitionPenalty;

  function resetKnobs() {
    setKnobs(PRESET_DEFAULTS[preset]);
    showToast(`Prosody reset to the ${preset} preset.`);
  }

  async function copyText() {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedText(true);
      window.setTimeout(() => setCopiedText(false), 2000);
    } catch {
      setError("Copy failed — your browser blocked clipboard access. Select the text manually.");
    }
  }

  function loadHistoryEntry(h: HistoryEntry) {
    setText(h.text.slice(0, MAX_CHARS));
    if (voices.some((v) => v.voice_id === h.voice_id)) {
      voiceChosenRef.current = true;
      setVoiceId(h.voice_id);
    }
    if (h.preset === "natural" || h.preset === "warm" || h.preset === "firm" || h.preset === "default") {
      pickPreset(h.preset);
    }
    setError("");
    setStatus("");
    showToast("Loaded from history — press Generate to re-create it.");
    topRef.current?.scrollIntoView({ behavior: "smooth" });
  }

  function removeHistoryEntry(index: number) {
    setHistory((prev) => {
      const next = prev.filter((_, i) => i !== index);
      localStorage.setItem(HISTORY_KEY, JSON.stringify(next));
      return next;
    });
  }

  function clearHistory() {
    if (!confirmClear) {
      setConfirmClear(true);
      window.setTimeout(() => setConfirmClear(false), 4000);
      return;
    }
    localStorage.removeItem(HISTORY_KEY);
    setHistory([]);
    setConfirmClear(false);
    showToast("History cleared.");
  }

  async function rateResult(value: number) {
    if (!audioMeta?.libraryId) return;
    const res = await fetch(`/api/library/${audioMeta.libraryId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rating: value }),
    });
    if (res.ok) setRating(value);
  }

  function addHistory(entry: HistoryEntry) {
    setHistory((prev) => {
      const next = [entry, ...prev].slice(0, MAX_HISTORY);
      try {
        localStorage.setItem(HISTORY_KEY, JSON.stringify(next));
      } catch {
        // Storage full / private mode: history is best-effort, generation is not.
      }
      return next;
    });
  }

  function showResult(blob: Blob, headers: Headers, forText: string, forVoice: string, take: number) {
    const url = URL.createObjectURL(blob);
    setAudioUrl((old) => {
      if (old) URL.revokeObjectURL(old);
      return url;
    });
    const latency = headers.get("X-XploClone-Latency-Ms") ?? "?";
    const returnedPreset = headers.get("X-XploClone-Preset") ?? preset;
    const watermark = headers.get("X-Watermark") ?? "perth-unverified";
    const usedEngine = headers.get("X-XploClone-Engine") ?? "";
    if (compareRef.current) {
      setCompareResults((prev) => [...prev, { engine: usedEngine, url: URL.createObjectURL(blob), latency, watermark }]);
    }
    setAudioMeta({
      size: blob.size,
      latency,
      preset: returnedPreset,
      watermark,
      take: Number(headers.get("X-Take") ?? take) || take,
      cache: headers.get("X-Cache") ?? "",
      libraryId: headers.get("X-Library-Id") ?? "",
    });
    setRating(0);
    setStatus(`Generated in ${latency} ms · ${forText.length} chars · ${forVoice} · ${returnedPreset}`);
    addHistory({
      text: forText,
      voice_id: forVoice,
      preset: returnedPreset,
      chars: forText.length,
      latency_ms: latency,
      at: new Date().toISOString(),
      status: "done",
      engine: usedEngine,
    });
  }

  function clearActive() {
    try {
      localStorage.removeItem(ACTIVE_KEY);
    } catch {}
  }

  // take 1 = the normal Generate; "Another take" asks for take N+1, which
  // the API treats as a NEW generation (the engines sample, so takes differ).
  // override: the "Test" buttons pass their own text and voice.
  async function generate(
    take = 1,
    override?: { text?: string; voiceId?: string; engine?: string },
  ): Promise<boolean> {
    const useText = override?.text ?? text;
    const useVoice = override?.voiceId ?? voiceId;
    const useEngine = override?.engine ?? engine;
    if (useText.trim().length === 0 || busy) return false;
    setError("");
    setLastFailedEngine(null);
    setStatus("");
    setBusy(true);
    const jid = newJobId();
    setJobId(jid);
    setJob(null);
    setCancelling(false);
    expectedTotalRef.current = null;
    setPolling(true);
    try {
      localStorage.setItem(ACTIVE_KEY, JSON.stringify({ jobId: jid, text: useText, voiceId: useVoice, take }));
    } catch {}
    const useStream = streamPlay && !compareRef.current && voices.find((v) => v.voice_id === useVoice)?.language !== "ur";
    try {
      if (useStream) {
        return await playWhileGenerating(jid, useText, useVoice, useEngine, take);
      }
      const res = await fetch("/api/tts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          voice_id: useVoice,
          text: useText,
          // Style presets are Chatterbox knobs: other engines refuse them.
          ...(takesPresets(useEngine)
            ? {
                preset,
                exaggeration: knobs.exaggeration,
                cfg_weight: knobs.cfgWeight,
                temperature: knobs.temperature,
                top_p: knobs.topP,
                repetition_penalty: knobs.repetitionPenalty,
              }
            : {}),
          ...(useEngine ? { engine: useEngine } : {}),
          take,
          job_id: jid,
        }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        const detail = body?.detail;
        const message =
          typeof detail === "string" ? detail : detail?.message ?? `Request failed (${res.status})`;
        if (res.status === 409 && detail?.code === "cancelled") {
          setStatus(message);
          addHistory({ text: useText, voice_id: useVoice, preset, chars: useText.length, latency_ms: "—", at: new Date().toISOString(), status: "cancelled" });
        } else {
          setError(message);
          setLastFailedEngine(useEngine || "default");
          addHistory({ text: useText, voice_id: useVoice, preset, chars: useText.length, latency_ms: "—", at: new Date().toISOString(), status: "error", engine: useEngine });
        }
        return false;
      }
      const blob = await res.blob();
      showResult(blob, res.headers, useText, useVoice, take);
      return true;
    } catch {
      setError("Network error — is the API server running? Check the Health page.");
      return false;
    } finally {
      setBusy(false);
      clearActive();
      // One last poll shows the final state (done / cancelled / error).
      window.setTimeout(() => setPolling(false), 2500);
    }
  }

  function ttsBody(useText: string, useVoice: string, useEngine: string, take: number, jid: string) {
    return {
      voice_id: useVoice,
      text: useText,
      ...(takesPresets(useEngine)
        ? {
            preset,
            exaggeration: knobs.exaggeration,
            cfg_weight: knobs.cfgWeight,
            temperature: knobs.temperature,
            top_p: knobs.topP,
            repetition_penalty: knobs.repetitionPenalty,
          }
        : {}),
      ...(useEngine ? { engine: useEngine } : {}),
      take,
      job_id: jid,
    };
  }

  // Each sentence is played as soon as it arrives; the WAV for download and
  // the Library is built when the last one is in. A stream that breaks is a
  // failure: what was heard is not kept as a result.
  async function playWhileGenerating(jid: string, useText: string, useVoice: string, useEngine: string, take: number): Promise<boolean> {
    const fail = (message: string, status: "error" | "cancelled") => {
      if (status === "cancelled") setStatus(message);
      else setError(message);
      if (status === "error") setLastFailedEngine(useEngine || "default");
      addHistory({ text: useText, voice_id: useVoice, preset, chars: useText.length, latency_ms: "—", at: new Date().toISOString(), status, engine: useEngine });
      return false;
    };
    audioCtxRef.current?.close().catch(() => {});
    const ctx = new AudioContext({ sampleRate: 24000 });
    audioCtxRef.current = ctx;
    let next = 0;
    const parts: Uint8Array[] = [];
    let carry: Uint8Array | null = null;
    const started = performance.now();
    const res = await fetch("/api/tts/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(ttsBody(useText, useVoice, useEngine, take, jid)),
    });
    if (!res.ok || !res.body) {
      void ctx.close();
      const body = await res.json().catch(() => ({}));
      const detail = body?.detail;
      const message = typeof detail === "string" ? detail : detail?.message ?? `Request failed (${res.status})`;
      return fail(message, res.status === 409 && detail?.code === "cancelled" ? "cancelled" : "error");
    }
    const reader = res.body.getReader();
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        let bytes = value;
        if (carry) {
          const joined = new Uint8Array(carry.length + bytes.length);
          joined.set(carry);
          joined.set(bytes, carry.length);
          bytes = joined;
          carry = null;
        }
        if (bytes.length % 2) {
          carry = bytes.slice(bytes.length - 1);
          bytes = bytes.slice(0, bytes.length - 1);
        }
        if (!bytes.length) continue;
        parts.push(bytes);
        const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
        const buf = ctx.createBuffer(1, bytes.length / 2, 24000);
        const ch = buf.getChannelData(0);
        for (let i = 0; i < ch.length; i++) ch[i] = view.getInt16(i * 2, true) / 32768;
        const src = ctx.createBufferSource();
        src.buffer = buf;
        src.connect(ctx.destination);
        next = Math.max(next, ctx.currentTime + 0.05);
        src.start(next);
        next += buf.duration;
      }
    } catch {
      void ctx.close();
      // Why did it stop? The job says: cancelled, or failed.
      const j = await fetch(`/api/jobs/${jid}`, { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
      if (j?.stage === "cancelled") return fail(j.message || "Cancelled.", "cancelled");
      return fail(
        (j?.error?.message ?? "The generation failed part-way.") + " The part you heard was not kept.",
        "error",
      );
    }
    const total = parts.reduce((n, p) => n + p.length, 0);
    const pcm = new Uint8Array(total);
    let o = 0;
    for (const p of parts) {
      pcm.set(p, o);
      o += p.length;
    }
    // The job knows the Library id once it is done (a cache hit has no job:
    // its Library id came with the answer).
    const cached = res.headers.get("X-Cache") === "hit";
    const j = cached
      ? null
      : await fetch(`/api/jobs/${jid}`, { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
    const headers = new Headers(res.headers);
    headers.set("X-XploClone-Latency-Ms", String(Math.round(performance.now() - started)));
    if (j?.library_id) headers.set("X-Library-Id", j.library_id);
    showResult(wavFromPcm16(pcm), headers, useText, useVoice, take);
    return true;
  }

  async function cancelJob() {
    if (!jobId) return;
    setCancelling(true);
    try {
      await fetch(`/api/jobs/${jobId}/cancel`, { method: "POST" });
    } catch {
      setCancelling(false);
    }
  }

  // Poll the job every 2 s while it runs (also keeps it alive: a job nobody
  // polls for a minute is stopped — closed tab).
  useEffect(() => {
    if (!jobId || !polling) return;
    let stopped = false;
    async function tick() {
      try {
        const r = await fetch(`/api/jobs/${jobId}`, { cache: "no-store" });
        if (stopped) return;
        if (r.status === 404) {
          if (resumedRef.current) {
            setError("That generation is no longer known to the server (it may have restarted).");
            setBusy(false);
            setPolling(false);
            clearActive();
          }
          return;
        }
        if (!r.ok) return;
        const d = (await r.json()) as JobStatus;
        setJob(d);
        if (expectedTotalRef.current === null && d.eta_s !== null && d.stage === "generating") {
          expectedTotalRef.current = d.elapsed_s + d.eta_s;
        }
        // A resumed page has no HTTP response to wait for: finish here.
        if (resumedRef.current && (d.stage === "done" || d.stage === "error" || d.stage === "cancelled")) {
          resumedRef.current = false;
          setPolling(false);
          setBusy(false);
          let saved: { text?: string; voiceId?: string; take?: number } = {};
          try {
            saved = JSON.parse(localStorage.getItem(ACTIVE_KEY) ?? "{}");
          } catch {}
          clearActive();
          if (d.stage === "done") {
            const a = await fetch(`/api/jobs/${d.job_id}/audio`);
            if (a.ok) showResult(await a.blob(), a.headers, saved.text ?? "", d.voice_id, saved.take ?? 1);
          } else if (d.stage === "error") {
            setError(d.message || d.error?.message || "The generation failed.");
          } else {
            setStatus(d.message || "Cancelled.");
          }
        }
      } catch {
        // network blip: try again on the next tick
      }
    }
    void tick();
    const id = window.setInterval(() => void tick(), 2000);
    return () => {
      stopped = true;
      window.clearInterval(id);
    };
  }, [jobId, polling]);

  // A reload while a job runs: pick it up again instead of starting over.
  useEffect(() => {
    void (async () => {
      try {
        const r = await fetch("/api/jobs", { cache: "no-store" });
        if (!r.ok) return;
        const d = (await r.json()) as { jobs: JobStatus[] };
        const running = d.jobs?.[0];
        if (!running) {
          clearActive();
          return;
        }
        let saved: { jobId?: string; text?: string; voiceId?: string } = {};
        try {
          saved = JSON.parse(localStorage.getItem(ACTIVE_KEY) ?? "{}");
        } catch {}
        if (saved.jobId === running.job_id && saved.text) setText(saved.text);
        voiceChosenRef.current = true;
        setVoiceId(running.voice_id);
        resumedRef.current = true;
        setBusy(true);
        setJob(running);
        setJobId(running.job_id);
        setPolling(true);
        setStatus("Resumed the generation that was running.");
      } catch {}
    })();
  }, []);

  function runTest(lang: "en" | "ur") {
    const v = voices.find((x) => x.status === "loaded" && (lang === "ur" ? x.language === "ur" : x.language !== "ur"));
    if (!v) {
      setError(lang === "ur" ? "No Urdu voice is ready for a test." : "No English voice is ready for a test.");
      return;
    }
    const t = lang === "ur" ? TEST_UR : TEST_EN;
    voiceChosenRef.current = true;
    setVoiceId(v.voice_id);
    setText(t);
    void generate(1, { text: t, voiceId: v.voice_id });
  }

  // Compare: the same text on two engines, one after the other (never at the
  // same time: one engine runs at a time on this server).
  async function runCompare() {
    const pair = [engine || defaultEngine?.engine_id || "", compareEngine];
    if (!pair[1] || pair[0] === pair[1]) return;
    setCompareResults((prev) => {
      prev.forEach((r) => URL.revokeObjectURL(r.url));
      return [];
    });
    compareRef.current = true;
    try {
      for (const id of pair) {
        const ok = await generate(1, { engine: id });
        if (!ok) break;
      }
    } finally {
      compareRef.current = false;
    }
  }

  const selected = voices.find((v) => v.voice_id === voiceId);
  const voiceLang = langOf(selected?.language);
  const langEngines = enginesFor(engines, voiceLang);
  const installedEngines = langEngines.filter((e) => e.installed);
  const defaultEngine = langEngines.find((e) => e.default_for.includes(voiceLang));
  const chosenEngine = langEngines.find((e) => e.engine_id === (engine || defaultEngine?.engine_id));
  const presetsApply = takesPresets(engine || defaultEngine?.engine_id || "");
  const otherEngines = installedEngines.filter((e) => e.engine_id !== (engine || defaultEngine?.engine_id));
  // A different language: the chosen engine may not speak it — back to the default.
  useEffect(() => {
    setEngine((cur) => (cur && !langEngines.some((e) => e.engine_id === cur) ? "" : cur));
    setCompareEngine("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [voiceLang, engines.length]);
  const urdu = voices.find((v) => v.language === "ur");
  // The API reports engine "omnivoice" for Urdu only when the Urdu engine
  // container is installed (install.sh --urdu).
  const urduInstalled = urdu?.engine === "omnivoice";
  const urduSelected = selected?.language === "ur";
  const voiceUnavailable = selected?.status !== "loaded";
  const canGenerate = !busy && text.trim().length > 0 && !voiceUnavailable;

  return (
    <main ref={topRef} className="mx-auto max-w-6xl px-4 py-8 sm:py-10">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">Generate audio</h1>
          <p className="mt-1 text-sm text-zinc-600">
            Your own voices only. English (US / British), and Urdu (experimental,
            slow on a CPU) when the Urdu engine is installed.
          </p>
        </div>
        <Badge tone={voicesState === "error" ? "red" : "green"}>
          {voicesState === "loading"
            ? "Checking voices…"
            : voicesState === "error"
              ? "API unreachable"
              : `${voices.filter((v) => v.status === "loaded").length} of ${voices.length} voices ready`}
        </Badge>
      </div>

      {error && (
        <div role="alert" className="fade-in mt-5 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">
          <span>{error}</span>
          {lastFailedEngine && otherEngines.length > 0 && (
            <span className="flex flex-wrap gap-2">
              {otherEngines.map((e) => (
                <button
                  key={e.engine_id}
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    setEngine(e.engine_id);
                    void generate(1, { engine: e.engine_id });
                  }}
                  className="rounded-lg border border-red-300 bg-white px-3 py-1.5 text-xs font-medium text-red-800 hover:bg-red-100 disabled:opacity-40"
                  title="Nothing switches by itself: this runs the same text again on the engine you pick."
                >
                  Try with {engineName(e.engine_id)}
                </button>
              ))}
            </span>
          )}
          <button
            type="button"
            onClick={() => void loadVoices()}
            className="rounded-lg bg-red-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-red-800"
          >
            Retry
          </button>
        </div>
      )}

      <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,1fr)_340px]">
        {/* Main column: text, generate, result, history */}
        <div className="min-w-0 space-y-6">
          <section aria-labelledby="text-heading" className="rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm sm:p-6">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 id="text-heading" className="text-base font-semibold">
                <label htmlFor="text">Your text</label>
              </h2>
              <span className="text-xs text-zinc-500" aria-live="polite">
                {text.length} / {MAX_CHARS} characters
              </span>
            </div>
            <textarea
              id="text"
              value={text}
              onChange={(e) => setText(e.target.value.slice(0, MAX_CHARS))}
              rows={7}
              dir="auto"
              placeholder="Type or paste the text to speak…"
              className="mt-3 w-full rounded-xl border border-zinc-300 bg-white p-3 text-sm leading-relaxed focus:border-indigo-500"
            />
            <div className="mt-3 flex flex-wrap gap-2">
              <span className="mr-1 self-center text-xs font-medium text-zinc-500">Try a sample:</span>
              {SAMPLES.map((s) => (
                <button
                  key={s.id}
                  type="button"
                  onClick={() => {
                    setText(s.text);
                    setError("");
                    showToast(`Loaded the ${s.label.toLowerCase()} sample.`);
                  }}
                  className="rounded-full border border-zinc-300 bg-white px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-50"
                >
                  {s.label}
                </button>
              ))}
              <span className="flex-1" />
              <button
                type="button"
                onClick={() => runTest("en")}
                disabled={busy}
                title="One short English sentence: a quick check that everything works (e.g. after a restart)."
                className="rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-800 hover:bg-emerald-100 disabled:opacity-40"
              >
                Test English (1 sentence)
              </button>
              <button
                type="button"
                onClick={() => runTest("ur")}
                disabled={busy}
                title="Three Urdu words: the shortest possible Urdu check."
                className="rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-800 hover:bg-emerald-100 disabled:opacity-40"
              >
                Test Urdu (3 words)
              </button>
              <button
                type="button"
                onClick={() => void copyText()}
                disabled={text.length === 0}
                className="rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-50 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {copiedText ? "✓ Copied" : "Copy text"}
              </button>
              <button
                type="button"
                onClick={() => {
                  setText("");
                  setError("");
                }}
                disabled={text.length === 0}
                className="rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-50 disabled:cursor-not-allowed disabled:opacity-40"
              >
                Clear text
              </button>
            </div>
            <p className="mt-3 text-xs leading-relaxed text-zinc-500">
              Short sentences, one idea per sentence, sound the most human. Commas give
              short pauses, full stops longer ones. Tags{" "}
              <code className="rounded bg-zinc-100 px-1">[laugh]</code>{" "}
              <code className="rounded bg-zinc-100 px-1">[sigh]</code>{" "}
              <code className="rounded bg-zinc-100 px-1">[chuckle]</code> are the only ones
              that pass through — anything else is stripped.
            </p>
          </section>

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={() => void generate()}
              disabled={!canGenerate}
              title={
                voiceUnavailable
                  ? "This voice is unavailable — no reference recording on the server yet."
                  : text.trim().length === 0
                    ? "Enter some text first."
                    : "Generate audio"
              }
              className="w-full rounded-xl bg-zinc-900 px-6 py-3 text-sm font-semibold text-white hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-40 sm:w-auto"
            >
              {busy
                ? `Generating… ${Math.floor(elapsed / 60)}:${String(elapsed % 60).padStart(2, "0")}`
                : "Generate audio"}
            </button>
            {!urduSelected && (
              <label className="flex items-center gap-2 text-sm text-zinc-600" title="Each sentence plays as soon as it is ready. A reload stops a generation started this way.">
                <input
                  type="checkbox"
                  checked={streamPlay}
                  onChange={(e) => {
                    setStreamPlay(e.target.checked);
                    try {
                      localStorage.setItem(STREAM_KEY, e.target.checked ? "1" : "0");
                    } catch {}
                  }}
                />
                Play while it generates
              </label>
            )}
            {voiceUnavailable && (
              <p className="text-sm text-amber-700">
                This voice is unavailable — no reference recording on the server yet.
                Upload a recording of your voice on the{" "}
                <a href="/voices" className="font-medium underline">
                  Voices
                </a>{" "}
                page to enable it.
              </p>
            )}
            {urduSelected && !voiceUnavailable && (
              <p className="text-sm text-zinc-600">
                Urdu runs on the CPU: one sentence can take several minutes. The progress bar
                shows real decoding progress; you can Cancel at any time, and a reload picks the
                job up again. Style presets apply to English only.
              </p>
            )}
          </div>

          {jobId && (busy || job) && (
            <JobProgress
              job={job}
              cancelling={cancelling}
              onCancel={() => void cancelJob()}
              expectedTotalS={job?.eta_initial_s ?? expectedTotalRef.current}
            />
          )}

          {status && <p className="text-sm text-zinc-600">{status}</p>}

          {audioUrl && audioMeta && (
            <section aria-label="Generated audio" className="fade-in rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm sm:p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-base font-semibold">Result</h2>
                <div className="flex flex-wrap gap-2">
                  <Badge tone="green">WAV · {formatBytes(audioMeta.size)}</Badge>
                  <Badge tone="grey">Watermark: {audioMeta.watermark}</Badge>
                </div>
              </div>
              <audio controls src={audioUrl} className="mt-4 w-full" />
              <div className="mt-4 flex flex-wrap gap-2">
                <a
                  href={audioUrl}
                  download={`xploclone-${voiceId}-${new Date().toISOString().slice(0, 10)}.wav`}
                  className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700"
                >
                  Download WAV
                </a>
                <button
                  type="button"
                  onClick={() => void generate(audioMeta.take + 1)}
                  disabled={busy || audioMeta.take >= 10}
                  title="Generate the same text again: each take sounds a little different — keep the best."
                  className="rounded-lg border border-zinc-300 bg-white px-4 py-2 text-sm font-medium text-zinc-700 hover:bg-zinc-50 disabled:opacity-40"
                >
                  Another take ({audioMeta.take + 1})
                </button>
                {audioMeta.libraryId && (
                  <>
                    <button
                      type="button"
                      aria-pressed={rating === 1}
                      onClick={() => void rateResult(rating === 1 ? 0 : 1)}
                      className={`rounded-lg border px-3 py-2 text-sm font-medium ${rating === 1 ? "border-emerald-600 bg-emerald-600 text-white" : "border-zinc-300 bg-white text-zinc-700 hover:bg-zinc-50"}`}
                    >
                      👍 Sounds like me
                    </button>
                    <button
                      type="button"
                      aria-pressed={rating === -1}
                      onClick={() => void rateResult(rating === -1 ? 0 : -1)}
                      className={`rounded-lg border px-3 py-2 text-sm font-medium ${rating === -1 ? "border-red-600 bg-red-600 text-white" : "border-zinc-300 bg-white text-zinc-700 hover:bg-zinc-50"}`}
                    >
                      👎 Not like me
                    </button>
                  </>
                )}
              </div>
              <p className="mt-3 text-xs text-zinc-500">
                Generated in {audioMeta.latency} ms · take {audioMeta.take} · preset {audioMeta.preset}
                {isCustom ? " (custom knobs)" : ""} · {voiceId}
                {audioMeta.cache === "hit" ? " · same request as before (from the cache)" : ""}
                {audioMeta.libraryId ? (
                  <>
                    {" "}· saved in the{" "}
                    <a href="/library" className="underline">
                      Library
                    </a>
                  </>
                ) : null}
              </p>
            </section>
          )}

          {compareResults.length > 0 && (
            <section aria-label="Engine comparison" className="fade-in rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm sm:p-6">
              <h2 className="text-base font-semibold">Comparison — same text, same voice</h2>
              <p className="mt-1 text-xs text-zinc-500">
                Listen to both, then keep the one that sounds more like you. Each was made by one
                engine only; both are saved in the Library.
              </p>
              <div className="mt-4 grid gap-4 sm:grid-cols-2">
                {compareResults.map((r) => (
                  <div key={r.url} className="rounded-xl border border-zinc-200 p-3">
                    <div className="flex flex-wrap items-center justify-between gap-2 text-sm font-medium">
                      {engineName(r.engine)}
                      <Badge tone="grey">Watermark: {r.watermark}</Badge>
                    </div>
                    <audio controls src={r.url} className="mt-3 w-full" />
                    <p className="mt-2 text-xs text-zinc-500">Generated in {r.latency} ms</p>
                  </div>
                ))}
              </div>
            </section>
          )}

          <section aria-labelledby="history-heading" className="rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm sm:p-6">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 id="history-heading" className="text-base font-semibold">
                History <span className="text-sm font-normal text-zinc-500">(last {MAX_HISTORY}, this browser only)</span>
              </h2>
              {history.length > 0 && (
                <button
                  type="button"
                  onClick={clearHistory}
                  className={`rounded-lg border px-3 py-1.5 text-xs font-medium ${
                    confirmClear
                      ? "border-red-300 bg-red-50 text-red-700 hover:bg-red-100"
                      : "border-zinc-300 bg-white text-zinc-700 hover:bg-zinc-50"
                  }`}
                >
                  {confirmClear ? "Click again to confirm clear" : "Clear history"}
                </button>
              )}
            </div>
            {history.length === 0 ? (
              <p className="mt-3 text-sm text-zinc-500">
                No generations yet. Your last {MAX_HISTORY} generations will appear here —
                click <strong>Load</strong> on any entry to put its text, voice and preset
                back into the form.
              </p>
            ) : (
              <ul className="mt-4 space-y-3">
                {history.map((h, i) => (
                  <li key={`${h.at}-${i}`} className="rounded-xl border border-zinc-200 bg-zinc-50 p-3 text-sm">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="font-medium">
                        {h.voice_id} · {h.preset ?? "default"} · {h.chars} chars ·{" "}
                        {h.status === "cancelled" ? "Cancelled" : h.status === "error" ? "Failed" : `${h.latency_ms} ms`}
                      </div>
                      <div className="flex gap-2">
                        <button
                          type="button"
                          onClick={() => loadHistoryEntry(h)}
                          className="rounded-lg border border-zinc-300 bg-white px-2.5 py-1 text-xs font-medium text-zinc-700 hover:bg-zinc-50"
                        >
                          Load
                        </button>
                        <button
                          type="button"
                          onClick={() => removeHistoryEntry(i)}
                          aria-label={`Delete history entry from ${new Date(h.at).toLocaleString()}`}
                          className="rounded-lg border border-zinc-300 bg-white px-2.5 py-1 text-xs font-medium text-zinc-700 hover:bg-red-50 hover:text-red-700"
                        >
                          Delete
                        </button>
                      </div>
                    </div>
                    <div className="mt-1 text-zinc-600">{h.text.slice(0, 120)}{h.text.length > 120 ? "…" : ""}</div>
                    <div className="mt-1 text-xs text-zinc-400">{new Date(h.at).toLocaleString()}</div>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>

        {/* Sidebar: voice + preset + advanced prosody */}
        <aside className="space-y-6">
          <section aria-labelledby="voice-heading" className="rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
            <h2 id="voice-heading" className="text-base font-semibold">Voice</h2>
            <p className="mt-1 text-xs text-zinc-500">
              Only your voice: English (US / British){" "}
              {urduInstalled ? "and Urdu." : "— Urdu when its engine is installed."}
            </p>
            <div className="mt-4 space-y-2" role="group" aria-label="Choose a voice">
              {voices
                .filter((v) => v.language !== "ur" || urduInstalled)
                .map((v) => {
                  const active = voiceId === v.voice_id;
                  const loaded = v.status === "loaded";
                  return (
                    <button
                      key={v.voice_id}
                      type="button"
                      onClick={() => {
                        voiceChosenRef.current = true;
                        setVoiceId(v.voice_id);
                      }}
                      disabled={!loaded}
                      aria-pressed={active}
                      title={loaded ? v.description : "Unavailable — no reference recording on the server yet."}
                      className={`flex w-full items-center justify-between gap-2 rounded-xl border p-3 text-left text-sm transition-colors ${
                        active
                          ? "border-zinc-900 bg-zinc-900 text-white"
                          : "border-zinc-300 bg-white hover:bg-zinc-50"
                      } disabled:cursor-not-allowed disabled:opacity-50`}
                    >
                      <span>
                        <span className="block font-medium">{voiceTitle(v)}</span>
                        <span className={`block text-xs ${active ? "text-zinc-300" : "text-zinc-500"}`}>
                          {v.voice_id}
                        </span>
                      </span>
                      <Badge tone={loaded ? "green" : "amber"}>
                        {loaded
                          ? "Ready"
                          : v.status === "needs_consent"
                            ? "Needs consent"
                            : v.reason === "no_recording"
                              ? "No recording yet"
                              : "Not ready"}
                      </Badge>
                    </button>
                  );
                })}
              {voices.length === 0 && (
                <p className="text-sm text-zinc-500">
                  {voicesState === "loading" ? (
                    "Loading voices…"
                  ) : (
                    <>
                      No voices yet — add your own on the <a className="underline" href="/voices">Voices page</a>.
                    </>
                  )}
                </p>
              )}
              {urdu && !urduInstalled && (
                <div className="flex w-full items-center justify-between gap-2 rounded-xl border border-zinc-200 bg-zinc-100 p-3 text-sm text-zinc-500">
                  <span>
                    <span className="block font-medium">Urdu</span>
                    <span className="block text-xs">
                      not installed — re-run the installer with <code>--urdu</code>
                    </span>
                  </span>
                  <Badge tone="grey">Off</Badge>
                </div>
              )}
            </div>
            {voicesState === "error" && (
              <button
                type="button"
                onClick={() => void loadVoices()}
                className="mt-3 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-xs font-medium text-zinc-700 hover:bg-zinc-50"
              >
                Retry loading voices
              </button>
            )}
          </section>

          <section aria-labelledby="engine-heading" className="rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
            <h2 id="engine-heading" className="text-base font-semibold">Engine</h2>
            <p className="mt-1 text-xs text-zinc-500">
              One engine per generation. If it fails you see why; nothing switches by itself.
            </p>
            <div className="mt-4 space-y-2" role="group" aria-label="Choose an engine">
              {langEngines.map((e) => {
                const active = (engine || defaultEngine?.engine_id) === e.engine_id;
                const isDefault = e.default_for.includes(voiceLang);
                return (
                  <button
                    key={e.engine_id}
                    type="button"
                    disabled={!e.installed || busy}
                    aria-pressed={active}
                    onClick={() => setEngine(isDefault ? "" : e.engine_id)}
                    title={e.installed ? e.notes : `Not installed: ${e.installed_detail}`}
                    className={`w-full rounded-xl border p-3 text-left text-sm ${
                      active ? "border-zinc-900 bg-zinc-900 text-white" : "border-zinc-300 bg-white hover:bg-zinc-50"
                    } disabled:cursor-not-allowed disabled:opacity-50`}
                  >
                    <span className="flex items-center justify-between gap-2">
                      <span className="font-medium">{engineName(e.engine_id)}</span>
                      {isDefault && <Badge tone="indigo">Default</Badge>}
                    </span>
                    <span className={`mt-1 block text-xs ${active ? "text-zinc-300" : "text-zinc-500"}`}>
                      {e.installed ? stateText(e) : `not installed — ${e.installed_detail}`}
                      {e.measured?.note ? ` · ${e.measured.note}` : ""}
                      {!e.commercial_use ? " · non-commercial weights" : ""}
                    </span>
                  </button>
                );
              })}
              {langEngines.length === 0 && <p className="text-sm text-zinc-500">Loading engines…</p>}
            </div>
            {otherEngines.length > 0 && (
              <div className="mt-4 rounded-xl border border-zinc-200 bg-zinc-50 p-3 text-sm">
                <label className="flex items-center gap-2 font-medium">
                  <input type="checkbox" checked={compare} onChange={(ev) => setCompare(ev.target.checked)} />
                  Compare two engines
                </label>
                {compare && (
                  <div className="mt-2 space-y-2">
                    <select
                      value={compareEngine}
                      onChange={(ev) => setCompareEngine(ev.target.value)}
                      className="w-full rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm"
                      aria-label="Second engine"
                    >
                      <option value="">Choose the second engine…</option>
                      {otherEngines.map((e) => (
                        <option key={e.engine_id} value={e.engine_id}>
                          {engineName(e.engine_id)}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      disabled={!compareEngine || busy || !canGenerate}
                      onClick={() => void runCompare()}
                      className="w-full rounded-lg bg-indigo-600 px-3 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-40"
                    >
                      Generate with both, one after the other
                    </button>
                    <p className="text-xs text-zinc-500">
                      Runs {engineName(chosenEngine?.engine_id ?? "")} first, then the second engine.
                      Cancel stops the one that is running.
                    </p>
                  </div>
                )}
              </div>
            )}
          </section>

          <section aria-labelledby="preset-heading" className="rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
            <div className="flex items-center justify-between gap-2">
              <h2 id="preset-heading" className="text-base font-semibold">Style preset</h2>
              {isCustom && <Badge tone="indigo">Custom</Badge>}
            </div>
            {!presetsApply && (
              <p className="mt-2 rounded-lg bg-amber-50 p-2 text-xs text-amber-800">
                Presets are Chatterbox settings. {engineName(engine)} uses its own defaults, so
                they are not sent with this generation.
              </p>
            )}
            <div className="mt-4 grid grid-cols-2 gap-2" role="group" aria-label="Choose a style preset">
              {PRESETS.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => pickPreset(p.id)}
                  title={p.hint}
                  aria-pressed={preset === p.id && !isCustom}
                  className={`rounded-xl border p-3 text-left text-sm transition-colors ${
                    preset === p.id && !isCustom
                      ? "border-zinc-900 bg-zinc-900 text-white"
                      : "border-zinc-300 bg-white hover:bg-zinc-50"
                  }`}
                >
                  <span className="block font-medium">{p.label}</span>
                  <span className={`block text-xs ${preset === p.id && !isCustom ? "text-zinc-300" : "text-zinc-500"}`}>
                    {p.hint}
                  </span>
                </button>
              ))}
            </div>
            <p className="mt-3 text-xs leading-relaxed text-zinc-500">
              Natural is the recommended starting point. Higher exaggeration = more human
              variation, lower CFG = less anchored to the reference. Note: Chatterbox
              Turbo 0.1.7 ignores exaggeration/CFG, so presets vary the voice through
              sampling (temperature/top-p) — change one knob at a time and re-listen
              to the same script.
            </p>
            <button
              type="button"
              onClick={() => setShowAdvanced((v) => !v)}
              aria-expanded={showAdvanced}
              aria-controls="advanced-prosody"
              className="mt-4 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm font-medium text-zinc-700 hover:bg-zinc-50"
            >
              {showAdvanced ? "Hide advanced prosody ↑" : "Advanced prosody…"}
            </button>
            {showAdvanced && (
              <div id="advanced-prosody" className="mt-4 space-y-5 border-t border-zinc-100 pt-4">
                <div>
                  <label className="block text-sm font-medium" htmlFor="exaggeration">
                    Exaggeration — {knobs.exaggeration.toFixed(2)}
                  </label>
                  <input
                    id="exaggeration"
                    type="range"
                    min={0}
                    max={1}
                    step={0.05}
                    value={knobs.exaggeration}
                    onChange={(e) => setKnobs((k) => ({ ...k, exaggeration: Number(e.target.value) }))}
                    className="mt-2 w-full"
                  />
                  <p className="text-xs text-zinc-500">Preset default: {PRESET_DEFAULTS[preset].exaggeration.toFixed(2)} · no audible effect on Turbo 0.1.7</p>
                </div>
                <div>
                  <label className="block text-sm font-medium" htmlFor="cfg">
                    CFG weight — {knobs.cfgWeight.toFixed(2)}
                  </label>
                  <input
                    id="cfg"
                    type="range"
                    min={0}
                    max={1}
                    step={0.05}
                    value={knobs.cfgWeight}
                    onChange={(e) => setKnobs((k) => ({ ...k, cfgWeight: Number(e.target.value) }))}
                    className="mt-2 w-full"
                  />
                  <p className="text-xs text-zinc-500">Preset default: {PRESET_DEFAULTS[preset].cfgWeight.toFixed(2)} · no audible effect on Turbo 0.1.7</p>
                </div>
                <div>
                  <label className="block text-sm font-medium" htmlFor="temperature">
                    Temperature — {knobs.temperature.toFixed(2)}
                  </label>
                  <input
                    id="temperature"
                    type="range"
                    min={0.1}
                    max={1.5}
                    step={0.05}
                    value={knobs.temperature}
                    onChange={(e) => setKnobs((k) => ({ ...k, temperature: Number(e.target.value) }))}
                    className="mt-2 w-full"
                  />
                  <p className="text-xs text-zinc-500">Preset default: {PRESET_DEFAULTS[preset].temperature.toFixed(2)} · this one Turbo honours — raise if still flat, lower if unstable</p>
                </div>
                <div>
                  <label className="block text-sm font-medium" htmlFor="top-p">
                    Top-p — {knobs.topP.toFixed(2)}
                  </label>
                  <input
                    id="top-p"
                    type="range"
                    min={0.05}
                    max={1}
                    step={0.05}
                    value={knobs.topP}
                    onChange={(e) => setKnobs((k) => ({ ...k, topP: Number(e.target.value) }))}
                    className="mt-2 w-full"
                  />
                  <p className="text-xs text-zinc-500">Preset default: {PRESET_DEFAULTS[preset].topP.toFixed(2)}</p>
                </div>
                <div>
                  <label className="block text-sm font-medium" htmlFor="rep-penalty">
                    Repetition penalty — {knobs.repetitionPenalty.toFixed(2)}
                  </label>
                  <input
                    id="rep-penalty"
                    type="range"
                    min={1}
                    max={2}
                    step={0.05}
                    value={knobs.repetitionPenalty}
                    onChange={(e) => setKnobs((k) => ({ ...k, repetitionPenalty: Number(e.target.value) }))}
                    className="mt-2 w-full"
                  />
                  <p className="text-xs text-zinc-500">Preset default: {PRESET_DEFAULTS[preset].repetitionPenalty.toFixed(2)}</p>
                </div>
                <button
                  type="button"
                  onClick={resetKnobs}
                  className="w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm font-medium text-zinc-700 hover:bg-zinc-50"
                >
                  Reset to {preset} preset
                </button>
                <p className="text-xs text-zinc-500">
                  These knobs are recorded with every generation. Exaggeration/CFG take
                  effect only if the engine is ever swapped for the full Chatterbox
                  model.
                </p>
              </div>
            )}
          </section>

          <section aria-labelledby="limits-heading" className="rounded-2xl border border-zinc-200 bg-white p-5 text-sm shadow-sm">
            <h2 id="limits-heading" className="text-base font-semibold">What this UI cannot do yet</h2>
            <ul className="mt-3 list-disc space-y-1.5 pl-5 text-zinc-600">
              <li>
                Urdu is experimental: intelligible in tests, but not yet blind-tested for
                how much it sounds like you (target similarity 0.80), and slow on a CPU.
              </li>
              <li>Live-call streaming — Phase 3 (WebSocket, Xplogent).</li>
              <li>MP3 output — WAV / PCM16 only in Phase 1.</li>
              <li>Adding a voice — your voice only, by design.</li>
            </ul>
          </section>
        </aside>
      </div>

      {toast && (
        <div role="status" className="toast-in fixed bottom-5 left-1/2 z-50 -translate-x-1/2 rounded-full bg-zinc-900 px-4 py-2 text-sm font-medium text-white shadow-lg">
          {toast}
        </div>
      )}
    </main>
  );
}

export default function GeneratePage() {
  return (
    <Suspense fallback={<main className="mx-auto max-w-6xl px-4 py-10"><p className="text-sm text-zinc-500">Loading Generate…</p></main>}>
      <GenerateInner />
    </Suspense>
  );
}
