"use client";

// Frame around every signed-in page: a sidebar on desktop, a top bar with a
// drawer on phones. Shows at a glance whether each language is ready.

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { type ReactNode, useEffect, useState } from "react";
import { Icon, type IconName } from "@/components/Icon";
import { Button, Dialog, Field, IconButton } from "@/components/ui";
import { readError } from "@/lib/client";

type Role = "admin" | "member";
type Item = { href: string; label: string; icon: IconName; admin?: boolean };
const GROUPS: { title: string; items: Item[] }[] = [
  {
    title: "Create",
    items: [
      { href: "/", label: "Generate", icon: "generate" },
      { href: "/studio", label: "Studio", icon: "studio" },
      { href: "/library", label: "Library", icon: "library" },
    ],
  },
  {
    title: "Voice",
    items: [
      { href: "/voices", label: "Voices", icon: "voices" },
      { href: "/record", label: "Record", icon: "record" },
      { href: "/pronunciation", label: "Pronunciation", icon: "say" },
    ],
  },
  {
    title: "Server",
    items: [
      { href: "/health", label: "Status", icon: "health" },
      { href: "/users", label: "People", icon: "users", admin: true },
      { href: "/logs", label: "Logs", icon: "logs", admin: true },
      { href: "/keys", label: "API", icon: "key", admin: true },
    ],
  },
];

type Ready = { ready: boolean; reason: string };

function Readiness() {
  const [state, setState] = useState<Record<string, Ready> | "down" | null>(null);
  useEffect(() => {
    const load = () =>
      document.hidden
        ? undefined
        : fetch("/api/health", { cache: "no-store" })
            .then((r) => (r.ok ? r.json() : Promise.reject(new Error("down"))))
            .then((d) => setState(d.readiness ?? null))
            .catch(() => setState("down"));
    void load();
    const id = window.setInterval(() => void load(), 30_000);
    return () => window.clearInterval(id);
  }, []);
  if (!state) return null;
  const rows: [string, Ready][] =
    state === "down"
      ? [["Server", { ready: false, reason: "The API is not answering" }]]
      : [["English", state.en], ["Urdu", state.ur]];
  return (
    <Link href="/health" className="block rounded-[10px] px-2.5 py-2 text-xs text-zinc-600 hover:bg-zinc-100">
      {rows.map(([name, r]) => (
        <span key={name} className="flex items-center gap-2 py-0.5" title={r.reason}>
          <span className={`h-2 w-2 shrink-0 rounded-full ${r.ready ? "bg-emerald-500" : r.reason.includes("not installed") ? "bg-zinc-400" : "bg-amber-500"}`} />
          {name}
          <span className="ml-auto truncate pl-2 text-zinc-500">
            {r.ready ? "ready" : r.reason.includes("not installed") ? "off" : r.reason.includes("loading") ? "loading" : "not ready"}
          </span>
        </span>
      ))}
    </Link>
  );
}

function ThemeButton() {
  const [dark, setDark] = useState(false);
  useEffect(() => {
    const set = document.documentElement.dataset.theme;
    setDark(set ? set === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches);
  }, []);
  function toggle() {
    const next = dark ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    document.cookie = `xc_theme=${next}; path=/; max-age=31536000; samesite=lax`;
    setDark(!dark);
  }
  return <IconButton icon={dark ? "sun" : "moon"} label={dark ? "Light theme" : "Dark theme"} onClick={toggle} />;
}

function ChangePassword({ username, open, onClose }: { username: string; open: boolean; onClose: () => void }) {
  const [password, setPassword] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setMsg(null);
    const res = await fetch(`/api/users/${encodeURIComponent(username)}/password`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password }),
    }).catch(() => null);
    setBusy(false);
    if (res?.ok) {
      setPassword("");
      setMsg({ ok: true, text: "Password changed. Use the new one next time you sign in." });
    } else setMsg({ ok: false, text: res ? await readError(res) : "Could not reach the server." });
  }
  return (
    <Dialog open={open} onClose={onClose} title="Change your password">
      <form onSubmit={(e) => void save(e)} className="space-y-4">
        <Field label="New password" hint="At least 10 characters.">
          <input type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} className="input" />
        </Field>
        {msg && <p role={msg.ok ? "status" : "alert"} className={`text-sm ${msg.ok ? "text-emerald-700" : "text-red-700"}`}>{msg.text}</p>}
        <Button type="submit" variant="primary" busy={busy} disabled={password.length < 10} className="w-full">Save password</Button>
      </form>
    </Dialog>
  );
}

export function Logo() {
  return (
    <span className="flex items-center gap-2.5">
      <span aria-hidden="true" className="flex h-8 w-8 items-center justify-center rounded-[10px] bg-indigo-600 text-white">
        <Icon name="generate" size={18} />
      </span>
      <span className="text-[15px] font-semibold tracking-tight text-zinc-900">XploClone</span>
    </span>
  );
}

export default function AppShell({ username, role, children }: { username: string; role: Role; children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [menu, setMenu] = useState(false);
  const [pw, setPw] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => setMenu(false), [pathname]);
  useEffect(() => {
    if (!menu) return;
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setMenu(false);
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [menu]);

  async function signOut() {
    setSigningOut(true);
    setError("");
    const res = await fetch("/api/auth/logout", { method: "POST" }).catch(() => null);
    setSigningOut(false);
    if (!res?.ok) return setError("Sign-out failed — please try again.");
    router.push("/login");
    router.refresh();
  }

  const panel = (
    <div className="flex h-full flex-col">
      <nav aria-label="Main" className="flex-1 space-y-5 overflow-y-auto px-3 py-4">
        {GROUPS.map((g) => (
          <div key={g.title}>
            <p className="px-2.5 pb-1.5 text-xs font-medium text-zinc-500">{g.title}</p>
            <ul className="space-y-0.5">
              {g.items
                .filter((i) => !i.admin || role === "admin")
                .map((i) => {
                  const active = i.href === "/" ? pathname === "/" : pathname.startsWith(i.href);
                  return (
                    <li key={i.href}>
                      <Link
                        href={i.href}
                        aria-current={active ? "page" : undefined}
                        className={`flex min-h-10 items-center gap-3 rounded-[10px] px-2.5 text-sm transition-colors ${
                          active ? "bg-indigo-50 font-medium text-indigo-700" : "text-zinc-700 hover:bg-zinc-100 hover:text-zinc-900"
                        }`}
                      >
                        <Icon name={i.icon} />
                        {i.label}
                      </Link>
                    </li>
                  );
                })}
            </ul>
          </div>
        ))}
      </nav>
      <div className="space-y-2 border-t border-zinc-200 p-3">
        <Readiness />
        <div className="flex items-center gap-1 pl-2.5">
          <span className="min-w-0 flex-1 truncate text-sm">
            <span className="font-medium text-zinc-900">{username}</span>
            <span className="block text-xs text-zinc-500">{role === "admin" ? "Owner" : "Member"}</span>
          </span>
          {role === "member" && <IconButton icon="lock" label="Change password" onClick={() => setPw(true)} />}
          <ThemeButton />
          <IconButton icon="out" label="Sign out" disabled={signingOut} onClick={() => void signOut()} />
        </div>
        {error && <p role="alert" className="px-2.5 text-xs text-red-700">{error}</p>}
      </div>
    </div>
  );

  return (
    <div className="min-h-screen lg:pl-60">
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-3 focus:z-50 focus:rounded-lg focus:bg-white focus:px-3 focus:py-2">
        Skip to the page
      </a>
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-60 flex-col border-r border-zinc-200 bg-white lg:flex">
        <Link href="/" className="px-5 pb-1 pt-5" aria-label="XploClone home"><Logo /></Link>
        <div className="min-h-0 flex-1">{panel}</div>
      </aside>
      <header className="sticky top-0 z-30 flex h-14 items-center justify-between border-b border-zinc-200 bg-white px-4 lg:hidden">
        <Link href="/" aria-label="XploClone home"><Logo /></Link>
        <IconButton icon={menu ? "close" : "menu"} label={menu ? "Close menu" : "Open menu"} aria-expanded={menu} onClick={() => setMenu((m) => !m)} />
      </header>
      {menu && (
        <div className="fixed inset-0 top-14 z-40 lg:hidden">
          <button type="button" aria-label="Close menu" className="absolute inset-0 bg-black/40" onClick={() => setMenu(false)} />
          <div className="rise relative h-full w-72 max-w-[85vw] bg-white shadow-xl">{panel}</div>
        </div>
      )}
      {children}
      <ChangePassword username={username} open={pw} onClose={() => setPw(false)} />
    </div>
  );
}
