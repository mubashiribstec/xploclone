// Failed-login limit (audit P1-4; per name since 2026-12-23): 10 wrong
// passwords in a minute for ONE name block that name until the minute passes —
// a friend mistyping theirs no longer locks the owner out. 40 across all names
// block everyone (guessing over many names). Resets on restart.
const loginFailures = new Map<string, number[]>();
export const MAX_LOGIN_FAILURES_PER_MIN = 10;
export const MAX_LOGIN_FAILURES_ALL_PER_MIN = 40;

function recent(key: string, now: number): number[] {
  const list = (loginFailures.get(key) ?? []).filter((t) => t > now - 60);
  if (list.length) loginFailures.set(key, list);
  else loginFailures.delete(key);
  return list;
}

export function loginBlockedFor(name: string, now = Date.now() / 1000): number {
  const waits = ([[`n:${name}`, MAX_LOGIN_FAILURES_PER_MIN], ["*", MAX_LOGIN_FAILURES_ALL_PER_MIN]] as const).map(([key, max]) => {
    const list = recent(key, now);
    return list.length < max ? 0 : Math.max(1, Math.ceil(60 - (now - list[list.length - max])));
  });
  return Math.max(...waits);
}

export function recordLoginFailure(name: string, now = Date.now() / 1000): void {
  for (const key of [`n:${name}`, "*"]) loginFailures.set(key, [...recent(key, now), now]);
  // Made-up names must not pile up in memory.
  if (loginFailures.size > 500) for (const k of [...loginFailures.keys()]) recent(k, now);
}
