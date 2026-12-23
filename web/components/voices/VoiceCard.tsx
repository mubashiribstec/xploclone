"use client";

// One of your voices: its state, what to do next, and (on demand) its
// recordings, uploads and "from a call".

import { useState } from "react";
import CallCandidates from "@/components/CallCandidates";
import Recordings from "@/components/voices/Recordings";
import ReferenceUpload from "@/components/voices/ReferenceUpload";
import { Badge, Button, Disclosure, LinkButton } from "@/components/ui";
import { type Voice, isUrdu, voiceState } from "@/lib/client";

export default function VoiceCard({ voice: v, onChange, onDelete }: { voice: Voice; onChange: () => void; onDelete: () => void }) {
  const [refresh, setRefresh] = useState(0);
  const st = voiceState(v);
  const needsConsent = v.status === "needs_consent";
  const off = v.reason === "urdu_not_installed";
  const empty = v.reason === "no_recording";
  const changed = () => {
    setRefresh((k) => k + 1);
    onChange();
  };
  return (
    <article aria-label={`${v.person}, ${v.label}`} className="card p-4 sm:p-5">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <div className="min-w-0 flex-1 basis-52">
          <h3 className="flex flex-wrap items-center gap-x-2.5 gap-y-1 font-semibold text-zinc-900">
            {v.label}
            <Badge tone={st.tone}>{st.text}</Badge>
          </h3>
          <p className="mt-0.5 text-sm text-zinc-600">{v.person}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {!off && (
            <LinkButton href={`/record?voice=${v.voice_id}`} icon="record" size="sm" variant={needsConsent || empty ? "primary" : "secondary"}>
              {needsConsent ? "Record consent" : empty ? "Record it" : "Record more"}
            </LinkButton>
          )}
          {st.ready && <LinkButton href={`/?voice=${v.voice_id}`} icon="generate" size="sm" variant="primary">Use it</LinkButton>}
          {v.can_delete && !v.builtin && <Button size="sm" variant="danger" onClick={onDelete}>Delete</Button>}
        </div>
      </div>
      {needsConsent && <p className="mt-3 text-sm text-zinc-600">First read a short consent statement aloud (about 10 seconds). Until then nobody can use this voice.</p>}
      {off && <p className="mt-3 text-sm text-zinc-600">The Urdu engine is not installed. On the server run <code className="rounded bg-zinc-100 px-1.5 py-0.5 text-xs">bash install.sh --lan --urdu</code></p>}
      {!needsConsent && !off && (
        <div className="mt-3 border-t border-zinc-200 pt-2">
          <Disclosure title="Recordings" hint={empty ? "none yet" : undefined}>
            <Recordings voiceId={v.voice_id} refreshKey={refresh} onChange={onChange} />
          </Disclosure>
          <Disclosure title="Upload a recording" open={empty}>
            <ReferenceUpload voiceId={v.voice_id} needsTranscript={isUrdu(v)} onDone={changed} />
          </Disclosure>
          <Disclosure title="Take my voice from a phone call">
            <CallCandidates voiceId={v.voice_id} hasRecording={!empty} needsTranscript={isUrdu(v)} onAdded={changed} />
          </Disclosure>
        </div>
      )}
    </article>
  );
}
