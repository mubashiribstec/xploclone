"use client";

// One script: write, generate each paragraph (or all that are missing, one
// after the other), listen, redo one, reorder, and download the whole.

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import JobProgress from "@/components/JobProgress";
import Player from "@/components/Player";
import { enginesFor, takesPresets } from "@/components/engines";
import { Icon } from "@/components/Icon";
import { Alert, Badge, Button, Card, IconButton, Page, Skeleton, Slider, buttonClass, useConfirm } from "@/components/ui";
import { StyleSettings, type SettingsValue } from "@/components/generate/Settings";
import { type Voice, duration, isUrdu, postJson, readError, store, voiceState, voiceTitle } from "@/lib/client";
import { DEFAULTS, isPreset, styleFor } from "@/lib/style";
import { useGeneration } from "@/lib/use-generation";
import { useEngines } from "@/lib/use-voices";

type Audio = { library_id: string; duration_s: number; engine: string; take: number; made_at: number };
// ``key`` stays the same when a new paragraph gets its id from the server, so
// the box you are typing in keeps its cursor.
type Block = { id: string; key?: string; text: string; audio: Audio | null; stale: boolean };
type Project = { id: string; title: string; voice_id: string; gap_ms: number; blocks: Block[] };

let localId = 0;

export default function Editor({ id, voices }: { id: string; voices: Voice[] }) {
  const router = useRouter();
  const [project, setProject] = useState<Project | null>(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState<"" | "saving" | "saved" | "failed">("");
  const [current, setCurrent] = useState<string | null>(null);
  const [runningAll, setRunningAll] = useState(false);
  const stopAll = useRef(false);
  const [settings, setSettings] = useState<SettingsValue>({ preset: "natural", tuning: DEFAULTS.natural, speed: 1, engine: "" });
  const { engines, failed: enginesFailed } = useEngines();
  const gen = useGeneration();
  const [confirm, ask] = useConfirm();
  const dirty = useRef(false);
  const latest = useRef<Project | null>(null);
  latest.current = project;
  const boxes = useRef(new Map<string, HTMLTextAreaElement>());

  useEffect(() => {
    const s = store.get<Partial<SettingsValue>>("xploclone-settings-v2", {});
    if (s.preset && isPreset(s.preset)) setSettings((c) => ({ ...c, preset: s.preset!, tuning: { ...DEFAULTS[s.preset!], ...s.tuning }, speed: s.speed ?? 1 }));
    fetch(`/api/projects/${id}`, { cache: "no-store" })
      .then(async (r) => (r.ok ? setProject(await r.json()) : setError(await readError(r))))
      .catch(() => setError("The voice server is not answering."));
  }, [id]);

  /** Save text, order, title and gap; new paragraphs get their id here. */
  const save = useCallback(async (): Promise<Project | null> => {
    const p = latest.current;
    if (!p) return null;
    dirty.current = false;
    setSaving("saving");
    const sent = p.blocks.map((b) => ({ id: b.id, text: b.text }));
    const r = await postJson(`/api/projects/${id}`, { title: p.title, gap_ms: p.gap_ms, blocks: sent }, "PATCH").catch(() => null);
    if (!r?.ok) {
      dirty.current = true;
      setSaving("failed");
      setError(r ? await readError(r) : "Not saved: the server is not answering. Your text is still here.");
      return null;
    }
    const saved = (await r.json()) as Project;
    // Keep anything typed while the save was on its way.
    setProject((now) => {
      if (!now) return saved;
      return {
        ...saved,
        title: now.title,
        gap_ms: now.gap_ms,
        blocks: now.blocks.map((b) => {
          const at = sent.findIndex((s) => s.id === b.id);
          const server = at >= 0 ? saved.blocks[at] : undefined;
          if (!server) return b;
          return { ...server, key: b.key, text: b.text, stale: b.text === server.text ? server.stale : server.audio !== null };
        }),
      };
    });
    setSaving("saved");
    setError("");
    return saved;
  }, [id]);

  const change = useCallback((f: (p: Project) => Project) => {
    dirty.current = true;
    setSaving("");
    setProject((p) => (p ? f(p) : p));
  }, []);
  // Saved a second after the last change, and before leaving the page.
  useEffect(() => {
    if (!project || !dirty.current || gen.busy) return;
    const t = window.setTimeout(() => void save(), 1000);
    return () => window.clearTimeout(t);
  }, [project, save, gen.busy]);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (dirty.current || gen.busy) e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [gen.busy]);

  const voice = voices.find((v) => v.voice_id === project?.voice_id);
  const urdu = isUrdu(voice);
  const lang = urdu ? "ur" : "en";
  const langEngines = useMemo(() => enginesFor(engines, lang), [engines, lang]);
  const defaultId = langEngines.find((e) => e.default_for.includes(lang))?.engine_id ?? "";
  const ready = voice !== undefined && voiceState(voice).ready;
  const known = engines.length > 0 || enginesFailed; // decides whether a style can be sent
  const filled = project?.blocks.filter((b) => b.text.trim()) ?? [];
  const missing = filled.filter((b) => !b.audio || b.stale);
  const seconds = filled.reduce((n, b) => n + (b.audio && !b.stale ? b.audio.duration_s : 0), 0) + (Math.max(0, filled.length - missing.length - 1) * (project?.gap_ms ?? 0)) / 1000;

  /** Generate one paragraph and attach the result to it. */
  async function make(index: number, take?: number): Promise<boolean> {
    const p = (dirty.current || latest.current?.blocks.some((b) => b.id.startsWith("new"))) ? await save() : latest.current;
    const block = p?.blocks[index];
    if (!p || !block) return false;
    setError("");
    setCurrent(block.id);
    const o = await gen.run({
      text: block.text,
      voiceId: p.voice_id,
      speed: settings.speed,
      take,
      style: takesPresets(defaultId) ? styleFor(settings.preset, settings.tuning) : undefined,
    });
    setCurrent(null);
    if (!o.ok) {
      setError(o.cancelled ? "" : `Paragraph ${index + 1}: ${o.message}`);
      return false;
    }
    if (!o.result.libraryId) {
      setError("The Library is turned off on this server, so Studio cannot keep the audio.");
      return false;
    }
    const r = await postJson(`/api/projects/${id}/blocks/${block.id}/audio`, { library_id: o.result.libraryId }).catch(() => null);
    if (!r?.ok) {
      setError(r ? await readError(r) : "The audio was made but could not be added.");
      return false;
    }
    const saved = (await r.json()) as Project;
    setProject((now) => now && { ...now, blocks: now.blocks.map((b) => { const s = saved.blocks.find((x) => x.id === b.id); return s ? { ...s, key: b.key, text: b.text, stale: b.text !== s.text || s.stale } : b; }) });
    return true;
  }

  async function makeAll() {
    setRunningAll(true);
    stopAll.current = false;
    for (let i = 0; i < (latest.current?.blocks.length ?? 0) && !stopAll.current; i++) {
      const b = latest.current!.blocks[i];
      if (!b.text.trim() || (b.audio && !b.stale)) continue;
      if (!(await make(i))) break; // stop at the first problem; what is made is kept
    }
    setRunningAll(false);
  }

  const move = (i: number, by: number) => change((p) => {
    const blocks = [...p.blocks];
    [blocks[i], blocks[i + by]] = [blocks[i + by], blocks[i]];
    return { ...p, blocks };
  });
  function addAfter(i: number) {
    const bid = `new${++localId}`;
    change((p) => ({ ...p, blocks: [...p.blocks.slice(0, i + 1), { id: bid, key: bid, text: "", audio: null, stale: false }, ...p.blocks.slice(i + 1)] }));
    requestAnimationFrame(() => boxes.current.get(bid)?.focus());
  }

  if (!project)
    return (
      <Page title="Studio" actions={<Link href="/studio" className={buttonClass("secondary")}>All scripts</Link>}>
        {error ? <Alert>{error}</Alert> : <Skeleton rows={3} />}
      </Page>
    );

  const done = filled.length > 0 && missing.length === 0;
  return (
    <main id="main" className="mx-auto w-full max-w-6xl px-4 py-6 sm:px-6 lg:py-9">
      <div className="mb-5 flex flex-wrap items-center gap-x-4 gap-y-2">
        <Link href="/studio" className="text-sm text-zinc-500 hover:text-zinc-900">Studio</Link>
        <Icon name="chevron" size={14} className="-mx-2 text-zinc-400" />
        <input
          aria-label="Name of the script"
          dir="auto"
          value={project.title}
          maxLength={120}
          onChange={(e) => change((p) => ({ ...p, title: e.target.value }))}
          className="min-w-0 flex-1 rounded-lg bg-transparent px-2 py-1 text-xl font-semibold tracking-tight text-zinc-900 hover:bg-zinc-100 focus:bg-white"
        />
        <span role="status" className="text-xs text-zinc-500">{saving === "saving" ? "Saving…" : saving === "saved" ? "Saved" : saving === "failed" ? "Not saved" : ""}</span>
      </div>
      <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="space-y-3">
          {error && <Alert actions={saving === "failed" ? <Button size="sm" onClick={() => void save()}>Save again</Button> : undefined}>{error}</Alert>}
          {voice && !ready && <Alert tone="amber">{voiceTitle(voice)}: {voiceState(voice).text.toLowerCase()}. You can write; generating has to wait.</Alert>}
          {project.blocks.map((b, i) => {
            const active = current === b.id;
            return (
              <article key={b.key ?? b.id} aria-label={`Paragraph ${i + 1}`} className={`card ${active ? "ring-2 ring-indigo-500" : ""}`}>
                <div className="flex gap-2 p-3 pb-0 sm:px-4">
                  <span className="w-6 shrink-0 pt-2 text-right text-xs tabular-nums text-zinc-400">{i + 1}</span>
                  <textarea
                    ref={(el) => void (el ? boxes.current.set(b.id, el) : boxes.current.delete(b.id))}
                    aria-label={`Text of paragraph ${i + 1}`}
                    dir="auto"
                    lang={lang}
                    value={b.text}
                    disabled={active}
                    placeholder="Write this paragraph…"
                    rows={Math.min(12, Math.max(2, Math.ceil(b.text.length / 80) + (b.text.match(/\n/g)?.length ?? 0)))}
                    onChange={(e) => change((p) => ({ ...p, blocks: p.blocks.map((x) => (x.id === b.id ? { ...x, text: e.target.value, stale: x.audio !== null } : x)) }))}
                    className="w-full resize-y rounded-lg bg-transparent px-2 py-1.5 text-[15px] leading-relaxed outline-none placeholder:text-zinc-400 focus:bg-zinc-50"
                  />
                </div>
                {b.audio && !active && (
                  <div className={`px-3 pt-2 sm:pl-14 sm:pr-4 ${b.stale ? "opacity-60" : ""}`}>
                    <Player key={b.audio.made_at} src={`/api/projects/${id}/blocks/${b.id}/audio?v=${b.audio.made_at}`} seconds={b.audio.duration_s} label={`paragraph ${i + 1}`} />
                  </div>
                )}
                {active && gen.busy && (
                  <div className="px-3 pt-2 sm:pl-14 sm:pr-4">
                    <JobProgress job={gen.job} cancelling={gen.cancelling} onCancel={() => { stopAll.current = true; void gen.cancel(); }} />
                  </div>
                )}
                <div className="flex items-center gap-1 p-2 sm:pl-14 sm:pr-3">
                  <Button
                    size="sm"
                    variant={b.audio && !b.stale ? "ghost" : "secondary"}
                    icon={b.audio && !b.stale ? "refresh" : "generate"}
                    disabled={!ready || !known || gen.busy || !b.text.trim() || (!b.stale && (b.audio?.take ?? 0) >= 10)}
                    onClick={() => void make(i, b.audio && !b.stale ? b.audio.take + 1 : 1)}
                  >
                    {b.audio && !b.stale ? "Another take" : "Generate"}
                  </Button>
                  {b.stale && <Badge tone="amber">Text changed</Badge>}
                  <span className="ml-auto" />
                  <IconButton icon="moveUp" label={`Move paragraph ${i + 1} up`} disabled={i === 0 || gen.busy} onClick={() => move(i, -1)} />
                  <IconButton icon="moveDown" label={`Move paragraph ${i + 1} down`} disabled={i === project.blocks.length - 1 || gen.busy} onClick={() => move(i, 1)} />
                  <IconButton icon="plus" label={`Add a paragraph after ${i + 1}`} disabled={gen.busy} onClick={() => addAfter(i)} />
                  <IconButton icon="trash" label={`Delete paragraph ${i + 1}`} disabled={gen.busy || project.blocks.length === 1} onClick={() => change((p) => ({ ...p, blocks: p.blocks.filter((x) => x.id !== b.id) }))} />
                </div>
              </article>
            );
          })}
          <Button variant="ghost" icon="plus" disabled={gen.busy} onClick={() => addAfter(project.blocks.length - 1)}>Add a paragraph</Button>
        </div>

        <div className="space-y-5 lg:sticky lg:top-6">
          <Card title="The whole script">
            <p className="text-sm text-zinc-600">
              {filled.length - missing.length} of {filled.length} paragraphs ready{seconds > 0 ? `, ${duration(seconds)}` : ""}
            </p>
            <div className="mt-2 h-2 overflow-hidden rounded-full bg-zinc-200" role="progressbar" aria-label="Paragraphs ready" aria-valuemin={0} aria-valuemax={filled.length || 1} aria-valuenow={filled.length - missing.length}>
              <div className="h-full rounded-full bg-emerald-500 transition-[width]" style={{ width: `${filled.length ? ((filled.length - missing.length) / filled.length) * 100 : 0}%` }} />
            </div>
            {runningAll ? (
              <Button className="mt-4 w-full" onClick={() => { stopAll.current = true; void gen.cancel(); }}>Stop</Button>
            ) : (
              <Button variant={done ? "secondary" : "primary"} icon="generate" className="mt-4 w-full" disabled={!ready || !known || gen.busy || missing.length === 0} onClick={() => void makeAll()}>
                {done ? "All generated" : `Generate ${missing.length === filled.length ? "all" : `the ${missing.length} missing`}`}
              </Button>
            )}
            {(runningAll || gen.busy) && <p className="mt-2 text-xs leading-relaxed text-zinc-500">Keep this tab open. Every finished paragraph is saved at once.</p>}
            <div className="mt-4 grid grid-cols-3 gap-2">
              {(["wav", "mp3", "srt"] as const).map((f) => (
                <a key={f} href={done ? `/api/projects/${id}/export?format=${f}` : undefined} aria-disabled={!done} className={buttonClass("secondary", "sm", done ? "" : "pointer-events-none opacity-45")} title={f === "srt" ? "Captions for video" : undefined}>
                  <Icon name="download" size={14} />
                  {f === "srt" ? "Captions" : f.toUpperCase()}
                </a>
              ))}
            </div>
            <div className="mt-5">
              <Slider label="Pause between paragraphs" min={0} max={3000} step={100} value={project.gap_ms} onChange={(gap_ms) => change((p) => ({ ...p, gap_ms }))} format={(v) => `${(v / 1000).toFixed(1)} s`} />
            </div>
          </Card>
          <StyleSettings value={settings} onChange={setSettings} engineId={defaultId} />
          <Button
            variant="ghost"
            icon="trash"
            className="w-full !text-red-700"
            disabled={gen.busy}
            onClick={() => ask({
              title: "Delete this script?",
              body: "The text and the audio of every paragraph are deleted. Generations in your Library stay.",
              action: "Delete script",
              run: async () => {
                const r = await fetch(`/api/projects/${id}`, { method: "DELETE" });
                if (!r.ok) return readError(r);
                dirty.current = false;
                router.push("/studio");
              },
            })}
          >
            Delete script
          </Button>
          {voice && <p className="text-center text-xs text-zinc-500">{voiceTitle(voice)}</p>}
        </div>
      </div>
      {confirm}
    </main>
  );
}
