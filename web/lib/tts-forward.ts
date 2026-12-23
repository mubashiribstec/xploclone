// Which fields of a browser TTS request reach the API (shared by /api/tts and
// /api/tts/stream). Only known fields are forwarded; the API validates them.

export function ttsForward(body: Record<string, unknown>, format: "wav" | "pcm16"): Record<string, unknown> {
  const forward: Record<string, unknown> = { voice_id: body.voice_id, text: body.text, format };
  for (const key of ["preset", "style", "exaggeration", "cfg_weight", "temperature", "top_p", "repetition_penalty", "speed", "take"]) {
    if (body[key] !== undefined) forward[key] = body[key];
  }
  // Portal job id (2026-12-07): the page polls /api/jobs/<id> and can cancel.
  if (typeof body.job_id === "string" && /^[0-9a-fA-F-]{8,64}$/.test(body.job_id)) {
    forward.job_id = body.job_id;
  }
  // Engine for this one job; the API checks it and never swaps it.
  if (typeof body.engine === "string" && /^[a-z0-9.-]{1,40}$/.test(body.engine)) {
    forward.engine = body.engine;
  }
  return forward;
}
