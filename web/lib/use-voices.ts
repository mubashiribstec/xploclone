"use client";

import { useCallback, useEffect, useState } from "react";
import type { EngineInfo } from "@/components/engines";
import type { Voice } from "@/lib/client";

/** The signed-in person's voices (admin with ``all``: everyone's, to manage). */
export function useVoices(all = false) {
  const [voices, setVoices] = useState<Voice[]>([]);
  const [state, setState] = useState<"loading" | "ok" | "error">("loading");
  const load = useCallback(async () => {
    const res = await fetch(`/api/voices${all ? "?all=1" : ""}`, { cache: "no-store" }).catch(() => null);
    if (!res?.ok) return setState("error");
    setVoices(((await res.json()).voices ?? []) as Voice[]);
    setState("ok");
  }, [all]);
  useEffect(() => void load(), [load]);
  // A voice whose engine is still loading becomes ready by itself: look again.
  const waiting = voices.some((v) => v.reason?.endsWith("loading"));
  useEffect(() => {
    if (!waiting) return;
    const id = window.setInterval(() => void load(), 5000);
    return () => window.clearInterval(id);
  }, [waiting, load]);
  return { voices, state, reload: load };
}

export function useEngines() {
  const [engines, setEngines] = useState<EngineInfo[]>([]);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    fetch("/api/engines", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error("engines"))))
      .then((d) => setEngines(d.engines ?? []))
      .catch(() => setFailed(true));
  }, []);
  return { engines, failed };
}
