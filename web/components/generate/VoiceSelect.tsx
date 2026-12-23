"use client";

import { LinkButton } from "@/components/ui";
import { type Voice, voiceState, voiceTitle } from "@/lib/client";

/** Pick a voice; the ones that cannot speak yet are listed with the reason. */
export default function VoiceSelect({ voices, value, onChange, disabled, loading }: { voices: Voice[]; value: string; onChange: (id: string) => void; disabled?: boolean; loading?: boolean }) {
  const selected = voices.find((v) => v.voice_id === value);
  const st = selected && voiceState(selected);
  return (
    <div>
      <label className="flex min-w-0 flex-col gap-1.5 text-sm">
        <span className="font-medium text-zinc-800">Voice</span>
        <select className="input min-h-11" value={value} disabled={disabled || voices.length === 0} onChange={(e) => onChange(e.target.value)}>
          {!selected && <option value="">{loading ? "Loading voices…" : "Choose a voice"}</option>}
          {voices.map((v) => {
            const s = voiceState(v);
            return (
              <option key={v.voice_id} value={v.voice_id} disabled={!s.ready}>
                {voiceTitle(v)}
                {s.ready ? "" : ` (${s.text.toLowerCase()})`}
              </option>
            );
          })}
        </select>
      </label>
      {st && !st.ready && (
        <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-amber-800">
          {st.text}.
          {(selected.status === "needs_consent" || selected.reason === "no_recording") && (
            <LinkButton size="sm" href={`/record?voice=${selected.voice_id}`} icon="record">Record this voice</LinkButton>
          )}
        </div>
      )}
    </div>
  );
}
