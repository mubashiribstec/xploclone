// Style presets (the numbers live in api/prosody.py — keep them equal).
// Chatterbox ignores exaggeration and CFG, so only the knobs that change the
// sound are offered; the API still accepts all of them.
import type { Knobs } from "@/lib/use-generation";

export const PRESETS = [
  { id: "natural", label: "Natural", hint: "Most human variation" },
  { id: "warm", label: "Warm", hint: "Softer, friendlier" },
  { id: "firm", label: "Firm", hint: "Steadier, more formal" },
  { id: "default", label: "Balanced", hint: "The engine's own setting" },
] as const;
export type PresetId = (typeof PRESETS)[number]["id"];

export type Tuning = Pick<Knobs, "temperature" | "top_p" | "repetition_penalty">;
export const DEFAULTS: Record<PresetId, Tuning> = {
  natural: { temperature: 0.9, top_p: 0.95, repetition_penalty: 1.2 },
  warm: { temperature: 0.85, top_p: 0.95, repetition_penalty: 1.2 },
  firm: { temperature: 0.75, top_p: 0.9, repetition_penalty: 1.3 },
  default: { temperature: 0.8, top_p: 0.95, repetition_penalty: 1.2 },
};
export const presetLabel = (id: string) => PRESETS.find((p) => p.id === id)?.label ?? id;
export const isPreset = (id: string): id is PresetId => PRESETS.some((p) => p.id === id);

/** What to send: the preset, plus only the knobs the person changed. */
export function styleFor(preset: PresetId, tuning: Tuning): { preset: string } & Partial<Tuning> {
  const changed = Object.entries(tuning).filter(([k, v]) => v !== DEFAULTS[preset][k as keyof Tuning]);
  return { preset, ...Object.fromEntries(changed) };
}
