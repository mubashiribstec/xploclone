// Engine list from GET /api/engines (2026-12-07): "install many engines, use
// one at a time". Shared by the Generate, Voices and Health pages.

export type EngineInfo = {
  engine_id: string;
  family: string;
  languages: string[];
  code_license: string;
  weights_license: string;
  commercial_use: boolean;
  revision: string;
  device: string;
  watermark: string;
  where: string;
  notes: string;
  needs_transcript: boolean;
  installed: boolean;
  installed_detail: string;
  state: string;
  default_for: string[];
  measured: { host?: string; rtf?: number; ram_gb?: number; load_s?: number; note?: string };
};

export const ENGINE_NAMES: Record<string, string> = {
  "chatterbox-nano": "Chatterbox Nano",
  "chatterbox-turbo": "Chatterbox Turbo",
  omnivoice: "OmniVoice (Urdu)",
  "qwen3-tts-1.7b": "Qwen3-TTS 1.7B",
};

export function engineName(id: string): string {
  return ENGINE_NAMES[id] ?? id;
}

/** "en" for English voices, "ur" for Urdu. */
export function langOf(voiceLanguage: string | undefined): "en" | "ur" {
  return voiceLanguage === "ur" ? "ur" : "en";
}

/** Engines that speak this language, installed first. */
export function enginesFor(engines: EngineInfo[], lang: "en" | "ur"): EngineInfo[] {
  return engines
    .filter((e) => e.languages.includes(lang))
    .sort((a, b) => Number(b.installed) - Number(a.installed));
}

/** Style presets are Chatterbox sampling knobs; other engines refuse them. */
export function takesPresets(engineId: string): boolean {
  return engineId === "" || engineId.startsWith("chatterbox-");
}

export function stateText(e: EngineInfo): string {
  if (!e.installed) return "not installed";
  switch (e.state) {
    case "loaded":
      return "loaded";
    case "not_loaded":
      return "ready (loads on first use)";
    case "loading":
      return "loading";
    case "failed":
      return "last load failed";
    case "unreachable":
      return "not answering";
    default:
      return e.state.replace(/_/g, " ");
  }
}
