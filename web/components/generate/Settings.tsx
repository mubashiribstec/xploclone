"use client";

// Everything besides voice and text: style, speed, engine, compare.

import type { EngineInfo } from "@/components/engines";
import { engineName, stateText, takesPresets } from "@/components/engines";
import { Badge, Button, Card, Disclosure, Slider } from "@/components/ui";
import { DEFAULTS, PRESETS, type PresetId, type Tuning, isPreset } from "@/lib/style";

export type SettingsValue = { preset: PresetId; tuning: Tuning; speed: number; engine: string };

const card = (active: boolean) =>
  `rounded-[10px] border p-3 text-left text-sm transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
    active ? "border-indigo-500 bg-indigo-50 ring-1 ring-indigo-500" : "border-zinc-300 bg-white hover:bg-zinc-50"
  }`;

export function StyleSettings({ value, onChange, engineId }: { value: SettingsValue; onChange: (v: SettingsValue) => void; engineId: string }) {
  const applies = takesPresets(engineId);
  const base = DEFAULTS[value.preset];
  const custom = (Object.keys(base) as (keyof Tuning)[]).some((k) => value.tuning[k] !== base[k]);
  const tune = (k: keyof Tuning) => (v: number) => onChange({ ...value, tuning: { ...value.tuning, [k]: v } });
  return (
    <Card title="Style" aside={custom && applies ? <Badge tone="indigo">Custom</Badge> : null}>
      {applies ? (
        <div className="grid grid-cols-2 gap-2" role="group" aria-label="Style">
          {PRESETS.map((p) => (
            <button key={p.id} type="button" aria-pressed={value.preset === p.id} onClick={() => isPreset(p.id) && onChange({ ...value, preset: p.id, tuning: DEFAULTS[p.id] })} className={card(value.preset === p.id)}>
              <span className="block font-medium text-zinc-900">{p.label}</span>
              <span className="block text-xs text-zinc-500">{p.hint}</span>
            </button>
          ))}
        </div>
      ) : (
        <p className="text-sm text-zinc-600">{engineId ? engineName(engineId) : "This engine"} has one speaking style. Speed still applies.</p>
      )}
      <div className="mt-5">
        <Slider label="Speed" min={0.8} max={1.3} step={0.05} value={value.speed} onChange={(speed) => onChange({ ...value, speed })} format={(v) => `${v.toFixed(2)}×`} />
      </div>
      {applies && (
        <div className="mt-3">
          <Disclosure title="Fine-tuning">
            <div className="space-y-5">
              <Slider label="Variation" min={0.1} max={1.5} step={0.05} value={value.tuning.temperature} onChange={tune("temperature")} hint="Higher: livelier, less predictable. Lower if words get lost." />
              <Slider label="Word choice range (top-p)" min={0.05} max={1} step={0.05} value={value.tuning.top_p} onChange={tune("top_p")} />
              <Slider label="Avoid repeating" min={1} max={2} step={0.05} value={value.tuning.repetition_penalty} onChange={tune("repetition_penalty")} hint="Raise it if a word or sound gets stuck." />
              {custom && <Button size="sm" onClick={() => onChange({ ...value, tuning: base })}>Reset</Button>}
            </div>
          </Disclosure>
        </div>
      )}
    </Card>
  );
}

export function EngineSettings({ engines, value, defaultId, onChange, busy, compareWith, onCompareWith, onCompare }: { engines: EngineInfo[]; value: string; defaultId: string; onChange: (id: string) => void; busy: boolean; compareWith: string; onCompareWith: (id: string) => void; onCompare: () => void }) {
  const current = value || defaultId;
  const others = engines.filter((e) => e.installed && e.engine_id !== current);
  return (
    <Card title="Engine">
      <div className="space-y-2" role="group" aria-label="Engine">
        {engines.filter((e) => e.installed).map((e) => (
          <button key={e.engine_id} type="button" disabled={busy} aria-pressed={current === e.engine_id} onClick={() => onChange(e.engine_id === defaultId ? "" : e.engine_id)} className={`w-full ${card(current === e.engine_id)}`} title={e.notes}>
            <span className="flex items-center justify-between gap-2">
              <span className="font-medium text-zinc-900">{engineName(e.engine_id)}</span>
              {e.engine_id === defaultId && <span className="text-xs text-zinc-500">default</span>}
            </span>
            <span className="mt-0.5 block text-xs text-zinc-500">
              {stateText(e)}
              {e.measured?.rtf ? `, about ${Math.round(e.measured.rtf)}× slower than speech` : ""}
              {!e.commercial_use ? ", private use only" : ""}
            </span>
          </button>
        ))}
        {engines.length === 0 && <p className="text-sm text-zinc-500">Loading engines…</p>}
      </div>
      {others.length > 0 && (
        <div className="mt-3">
          <Disclosure title="Compare two engines">
            <div className="space-y-2">
              <select className="input" aria-label="Second engine" value={compareWith} onChange={(e) => onCompareWith(e.target.value)}>
                <option value="">Second engine…</option>
                {others.map((e) => <option key={e.engine_id} value={e.engine_id}>{engineName(e.engine_id)}</option>)}
              </select>
              <Button className="w-full" disabled={!compareWith || busy} onClick={onCompare}>Say it with both</Button>
              <p className="text-xs leading-relaxed text-zinc-500">One after the other, then side by side for you to judge.</p>
            </div>
          </Disclosure>
        </div>
      )}
    </Card>
  );
}
