"use client";

// People (owner only; the API refuses members): logins for the people who use
// this server with the owner. Each adds and records their OWN voices; nobody,
// the owner included, can generate with someone else's.

import { useCallback, useEffect, useState } from "react";
import { Alert, Badge, Button, CopyButton, Dialog, Empty, Field, Page, Skeleton, useConfirm, useToast } from "@/components/ui";
import { postJson, readError, when } from "@/lib/client";

type User = { username: string; role: string; created_at: number; voices: string[] };

function newPassword(): string {
  // Only values below 248 (8 × 31), so every letter is equally likely.
  const abc = "abcdefghjkmnpqrstuvwxyz23456789";
  let out = "";
  while (out.length < 14) for (const b of crypto.getRandomValues(new Uint8Array(20))) if (b < 248 && out.length < 14) out += abc[b % 31];
  return out;
}

/** Add a login, or (with ``user``) set a new password for one. */
function LoginDialog({ user, onClose, onDone }: { user: string | null; onClose: () => void; onDone: () => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState(newPassword);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    const name = user ?? username.trim().toLowerCase();
    const r = await postJson(user ? `/api/users/${encodeURIComponent(user)}/password` : "/api/users", user ? { password } : { username: name, password }).catch(() => null);
    setBusy(false);
    if (!r?.ok) return setError(r ? await readError(r) : "Could not reach the server.");
    setDone(name);
    onDone();
  }
  if (done)
    return (
      <Dialog open onClose={onClose} title={user ? "Password changed" : "Login created"}>
        <p className="text-sm text-zinc-600">Give these to them privately. The password is not shown again.</p>
        <dl className="mt-3 space-y-1.5 rounded-xl bg-zinc-100 p-4 font-mono text-sm">
          <div className="flex justify-between gap-4"><dt className="text-zinc-500">Username</dt><dd>{done}</dd></div>
          <div className="flex justify-between gap-4"><dt className="text-zinc-500">Password</dt><dd className="break-all">{password}</dd></div>
        </dl>
        <div className="mt-4 flex justify-end gap-2">
          <CopyButton text={`Username: ${done}\nPassword: ${password}`} label="Copy both" />
          <Button variant="primary" onClick={onClose}>Done</Button>
        </div>
      </Dialog>
    );
  return (
    <Dialog open onClose={onClose} title={user ? `New password for ${user}` : "Add a person"}>
      <form onSubmit={(e) => void save(e)} className="space-y-4">
        {!user && (
          <Field label="Username" hint="Small letters, digits, - and _.">
            <input className="input" value={username} maxLength={32} autoCapitalize="none" autoComplete="off" onChange={(e) => setUsername(e.target.value)} />
          </Field>
        )}
        <Field label="Password" hint="At least 10 characters. They can change it after signing in.">
          <input className="input font-mono" value={password} maxLength={200} autoComplete="off" onChange={(e) => setPassword(e.target.value)} />
        </Field>
        {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
        <Button type="submit" variant="primary" className="w-full" busy={busy} disabled={password.length < 10 || (!user && username.trim().length < 2)}>{user ? "Change password" : "Create login"}</Button>
      </form>
    </Dialog>
  );
}

export default function PeoplePage() {
  const [users, setUsers] = useState<User[] | null>(null);
  const [error, setError] = useState("");
  const [dialog, setDialog] = useState<{ user: string | null } | null>(null);
  const [confirm, ask] = useConfirm();
  const [toast, showToast] = useToast();

  const load = useCallback(async () => {
    const r = await fetch("/api/users", { cache: "no-store" }).catch(() => null);
    if (!r?.ok) return setError(r ? await readError(r) : "The voice server is not answering.");
    setError("");
    setUsers((await r.json()).users);
  }, []);
  useEffect(() => void load(), [load]);

  return (
    <Page narrow title="People" intro="Give friends their own login. Each records and uses only their own voices. You can see and delete those voices, not speak with them." actions={<Button variant="primary" icon="plus" onClick={() => setDialog({ user: null })}>Add a person</Button>}>
      {error && <Alert actions={<Button size="sm" onClick={() => void load()}>Try again</Button>}>{error}</Alert>}
      {!users && !error && <Skeleton rows={2} />}
      {users?.length === 0 && <Empty icon="users" title="Just you so far"><p>Add a login for each person who wants to use their own voice here.</p></Empty>}
      {users && users.length > 0 && (
        <ul className="card divide-y divide-zinc-200">
          {users.map((u) => (
            <li key={u.username} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3.5 sm:px-5">
              <span className="min-w-0 flex-1 basis-40">
                <span className="block truncate font-medium text-zinc-900">{u.username}</span>
                <span className="block text-xs text-zinc-500">Added {when(u.created_at)}</span>
              </span>
              <Badge tone={u.voices.length ? "green" : "grey"}>{u.voices.length === 0 ? "No voice yet" : u.voices.length === 1 ? "1 voice" : `${u.voices.length} voices`}</Badge>
              <span className="flex gap-1">
                <Button size="sm" variant="ghost" onClick={() => setDialog({ user: u.username })}>New password</Button>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => ask({
                    title: `Delete ${u.username}?`,
                    body: u.voices.length ? "Their login, voices, recordings, Studio scripts and all audio made with them are deleted. This cannot be undone." : "They can no longer sign in.",
                    action: "Delete",
                    run: async () => {
                      const r = await fetch(`/api/users/${encodeURIComponent(u.username)}`, { method: "DELETE" });
                      if (!r.ok) return readError(r);
                      showToast(`${u.username} deleted.`);
                      await load();
                    },
                  })}
                >
                  Delete
                </Button>
              </span>
            </li>
          ))}
        </ul>
      )}
      {dialog && <LoginDialog key={dialog.user ?? ""} user={dialog.user} onClose={() => setDialog(null)} onDone={() => void load()} />}
      {confirm}
      {toast}
    </Page>
  );
}
