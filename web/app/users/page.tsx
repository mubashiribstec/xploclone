"use client";

import { useCallback, useEffect, useState } from "react";

// Users page (owner only; the API refuses members): logins for the people
// testing XploClone with the owner. Each member adds and records their OWN
// voices; nobody — the owner included — can generate with someone else's.
type User = { username: string; role: string; created_at: number; voices: string[] };

export default function UsersPage() {
  const [users, setUsers] = useState<User[]>([]);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const res = await fetch("/api/users");
    const d = await res.json().catch(() => ({}));
    if (res.ok) setUsers(d.users as User[]);
    else setMsg({ ok: false, text: d?.detail?.message ?? `Could not load logins (HTTP ${res.status}).` });
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  function makePassword() {
    const bytes = new Uint8Array(12);
    crypto.getRandomValues(bytes);
    setPassword(Array.from(bytes, (b) => "abcdefghjkmnpqrstuvwxyz23456789"[b % 31]).join(""));
  }

  async function create() {
    setBusy(true);
    setMsg(null);
    try {
      const res = await fetch("/api/users", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: username.trim().toLowerCase(), password }),
      });
      const d = await res.json().catch(() => ({}));
      if (res.ok) {
        setMsg({
          ok: true,
          text: `Login "${d.username}" created. Give them the username and password in person or by a private message — it is not shown again.`,
        });
        setUsername("");
        void load();
      } else {
        setMsg({ ok: false, text: d?.detail?.message ?? `Failed (HTTP ${res.status}).` });
      }
    } finally {
      setBusy(false);
    }
  }

  async function reset(name: string) {
    const pw = window.prompt(`New password for ${name} (at least 10 characters):`);
    if (!pw) return;
    const res = await fetch(`/api/users/${encodeURIComponent(name)}/password`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: pw }),
    });
    const d = await res.json().catch(() => ({}));
    setMsg(res.ok ? { ok: true, text: `Password for ${name} changed.` } : { ok: false, text: d?.detail?.message ?? "Failed." });
  }

  async function remove(u: User) {
    const what = u.voices.length ? ` and their ${u.voices.length} voice(s) with all recordings and generated audio` : "";
    if (!window.confirm(`Delete the login "${u.username}"${what}? This cannot be undone.`)) return;
    const res = await fetch(`/api/users/${encodeURIComponent(u.username)}`, { method: "DELETE" });
    const d = await res.json().catch(() => ({}));
    setMsg(res.ok ? { ok: true, text: `Deleted ${u.username}.` } : { ok: false, text: d?.detail?.message ?? "Failed." });
    void load();
  }

  return (
    <main className="mx-auto max-w-4xl px-4 py-8 sm:py-10">
      <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">Users</h1>
      <p className="mt-1 text-sm text-zinc-600">
        Logins for the people testing XploClone with you. Each person adds their own voices,
        records a consent statement, then the prompts. Only that person can use their voice —
        you cannot generate with it either, and they cannot use yours.
      </p>

      <section className="mt-6 rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
        <h2 className="text-base font-semibold">Add a login</h2>
        <div className="mt-3 flex flex-wrap items-end gap-3">
          <label className="text-sm">
            <span className="mb-1 block font-medium">Username</span>
            <input
              value={username}
              onChange={(e) => setUsername(e.target.value.slice(0, 32))}
              placeholder="e.g. ali"
              autoCapitalize="none"
              className="w-44 rounded-lg border border-zinc-300 p-2 text-sm"
            />
          </label>
          <label className="text-sm">
            <span className="mb-1 block font-medium">Password (10+ characters)</span>
            <input
              value={password}
              onChange={(e) => setPassword(e.target.value.slice(0, 200))}
              className="w-56 rounded-lg border border-zinc-300 p-2 font-mono text-sm"
            />
          </label>
          <button type="button" onClick={makePassword} className="rounded-lg border border-zinc-300 px-3 py-2 text-sm">
            Generate
          </button>
          <button
            type="button"
            onClick={() => void create()}
            disabled={busy || username.trim().length < 3 || password.length < 10}
            className="rounded-lg bg-zinc-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-40"
          >
            {busy ? "Adding…" : "Add login"}
          </button>
        </div>
        <p className="mt-2 text-xs text-zinc-500">
          They sign in at the same address with this username. Use the secure https address so the
          Record page can use their microphone.
        </p>
      </section>

      {msg && (
        <p role={msg.ok ? "status" : "alert"} className={`mt-4 rounded-lg p-3 text-sm ${msg.ok ? "bg-emerald-50 text-emerald-800" : "bg-red-50 text-red-700"}`}>
          {msg.text}
        </p>
      )}

      <section className="mt-6 rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
        <h2 className="text-base font-semibold">Logins ({users.length})</h2>
        {users.length === 0 ? (
          <p className="mt-2 text-sm text-zinc-500">No team logins yet.</p>
        ) : (
          <ul className="mt-3 divide-y divide-zinc-100">
            {users.map((u) => (
              <li key={u.username} className="flex flex-wrap items-center justify-between gap-2 py-3 text-sm">
                <span>
                  <strong>{u.username}</strong>
                  <span className="ml-2 text-xs text-zinc-500">
                    {u.voices.length ? u.voices.join(", ") : "no voices yet"} · since{" "}
                    {new Date(u.created_at * 1000).toLocaleDateString()}
                  </span>
                </span>
                <span className="flex gap-2">
                  <button type="button" onClick={() => void reset(u.username)} className="rounded-md border border-zinc-300 px-2 py-1 text-xs">
                    Reset password
                  </button>
                  <button type="button" onClick={() => void remove(u)} className="rounded-md border border-zinc-300 px-2 py-1 text-xs text-red-700">
                    Delete
                  </button>
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </main>
  );
}
