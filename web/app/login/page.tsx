"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Logo } from "@/components/shell/AppShell";
import { Alert, Button, Disclosure, Field } from "@/components/ui";
import { postJson, readError } from "@/lib/client";

export default function LoginPage() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const router = useRouter();

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setBusy(true);
    const r = await postJson("/api/auth/login", { username, password }).catch(() => null);
    if (r?.ok) {
      router.push("/");
      router.refresh();
      return; // stays busy until the next page is there
    }
    setBusy(false);
    setError(r ? await readError(r) : "Could not reach the server. Is it running?");
  }

  return (
    <main id="main" className="mx-auto flex min-h-screen max-w-sm flex-col justify-center px-4 py-12">
      <Logo />
      <h1 className="mt-8 text-2xl font-semibold tracking-tight">Sign in</h1>
      <form onSubmit={(e) => void submit(e)} className="mt-6 space-y-4">
        <Field label="Username" hint="Leave empty if this is your server.">
          <input id="username" className="input min-h-11" value={username} autoComplete="username" autoCapitalize="none" onChange={(e) => setUsername(e.target.value)} />
        </Field>
        <Field label="Password">
          <input id="password" className="input min-h-11" type={show ? "text" : "password"} value={password} autoComplete="current-password" onChange={(e) => setPassword(e.target.value)} />
        </Field>
        <label className="flex items-center gap-2 text-sm text-zinc-600"><input type="checkbox" checked={show} onChange={(e) => setShow(e.target.checked)} />Show password</label>
        {error && <Alert>{error}</Alert>}
        <Button type="submit" variant="primary" size="lg" className="w-full" busy={busy} disabled={!password}>Sign in</Button>
      </form>
      <div className="mt-6">
        <Disclosure title="Forgot your password?">
          <p className="text-sm leading-relaxed text-zinc-600">
            Members: ask the owner for a new one. Owner: run <code className="rounded bg-zinc-100 px-1.5 py-0.5 text-xs">bash install.sh --reset-password</code> on the server.
          </p>
        </Disclosure>
      </div>
    </main>
  );
}
