"use client";

// The shared component kit: one look for buttons, cards, alerts, dialogs.

import Link from "next/link";
import { type ButtonHTMLAttributes, type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { Icon, type IconName } from "@/components/Icon";

// ── Buttons ────────────────────────────────────────────────────────────────

const VARIANTS = {
  primary: "bg-indigo-600 text-white hover:bg-indigo-700 shadow-sm",
  secondary: "border border-zinc-300 bg-white text-zinc-800 hover:bg-zinc-50",
  ghost: "text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900",
  danger: "border border-red-200 bg-white text-red-700 hover:bg-red-50",
  dangerSolid: "bg-red-600 text-white hover:bg-red-700",
} as const;
const SIZES = { sm: "min-h-8 px-2.5 text-xs gap-1.5", md: "min-h-10 px-3.5 text-sm gap-2", lg: "min-h-12 px-6 text-base gap-2" } as const;

export function buttonClass(variant: keyof typeof VARIANTS = "secondary", size: keyof typeof SIZES = "md", extra = "") {
  return `inline-flex items-center justify-center rounded-[10px] font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${VARIANTS[variant]} ${SIZES[size]} ${extra}`;
}

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: keyof typeof VARIANTS;
  size?: keyof typeof SIZES;
  icon?: IconName;
  busy?: boolean;
};

export function Button({ variant, size, icon, busy, children, className = "", disabled, ...rest }: ButtonProps) {
  const px = size === "sm" ? 15 : 18;
  return (
    <button type="button" {...rest} disabled={disabled || busy} aria-busy={busy || undefined} className={buttonClass(variant, size, className)}>
      {busy ? <Spinner size={px} /> : icon ? <Icon name={icon} size={px} /> : null}
      {children}
    </button>
  );
}

/** An icon-only button always says what it does (name + tooltip). */
export function IconButton({ icon, label, className = "", ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { icon: IconName; label: string }) {
  return (
    <button
      type="button"
      {...rest}
      aria-label={label}
      title={label}
      className={`inline-flex h-9 w-9 items-center justify-center rounded-[10px] text-zinc-500 transition-colors hover:bg-zinc-100 hover:text-zinc-900 disabled:cursor-not-allowed disabled:opacity-35 ${className}`}
    >
      <Icon name={icon} size={17} />
    </button>
  );
}

export function LinkButton({ href, variant, size, icon, children, className = "" }: { href: string; variant?: keyof typeof VARIANTS; size?: keyof typeof SIZES; icon?: IconName; children: ReactNode; className?: string }) {
  return (
    <Link href={href} className={buttonClass(variant, size, className)}>
      {icon && <Icon name={icon} size={size === "sm" ? 15 : 18} />}
      {children}
    </Link>
  );
}

export function Spinner({ size = 18 }: { size?: number }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} className="spin shrink-0" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round">
      <path d="M12 3a9 9 0 1 1-9 9" />
    </svg>
  );
}

// ── Layout ─────────────────────────────────────────────────────────────────

export function Page({ title, intro, actions, children, narrow = false }: { title: string; intro?: ReactNode; actions?: ReactNode; children: ReactNode; narrow?: boolean }) {
  return (
    <main id="main" className={`mx-auto w-full px-4 py-6 sm:px-6 lg:py-9 ${narrow ? "max-w-4xl" : "max-w-6xl"}`}>
      <header className="mb-6 flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0 max-w-2xl">
          <h1 className="text-2xl font-semibold tracking-tight text-zinc-900">{title}</h1>
          {intro && <p className="mt-1 text-sm leading-relaxed text-zinc-600">{intro}</p>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </header>
      {children}
    </main>
  );
}

export function Card({ title, aside, children, className = "", label }: { title?: ReactNode; aside?: ReactNode; children: ReactNode; className?: string; label?: string }) {
  return (
    <section aria-label={label ?? (typeof title === "string" ? title : undefined)} className={`card p-4 sm:p-5 ${className}`}>
      {(title || aside) && (
        <div className="mb-3 flex items-center justify-between gap-3">
          <h2 className="text-[15px] font-semibold text-zinc-900">{title}</h2>
          {aside}
        </div>
      )}
      {children}
    </section>
  );
}

/** A section that opens on demand, with a one-line summary while closed. */
export function Disclosure({ title, hint, children, open }: { title: ReactNode; hint?: ReactNode; children: ReactNode; open?: boolean }) {
  // ``open`` is only the first state: a parent that re-renders must not close
  // a panel someone is reading (e.g. right after an upload).
  const [first] = useState(open);
  return (
    <details open={first} className="group">
      <summary className="flex min-h-10 items-center gap-2 rounded-lg py-1 text-sm font-medium text-zinc-800 hover:text-zinc-950">
        <Icon name="chevron" size={15} className="chev text-zinc-400" />
        <span>{title}</span>
        {hint && <span className="ml-auto truncate pl-3 text-xs font-normal text-zinc-500">{hint}</span>}
      </summary>
      <div className="pb-1 pl-6 pt-2">{children}</div>
    </details>
  );
}

export function Empty({ icon, title, children }: { icon: IconName; title: string; children?: ReactNode }) {
  return (
    <div className="card flex flex-col items-center px-6 py-14 text-center">
      <span className="mb-4 flex h-12 w-12 items-center justify-center rounded-full bg-zinc-100 text-zinc-500">
        <Icon name={icon} size={22} />
      </span>
      <p className="font-medium text-zinc-900">{title}</p>
      {children && <div className="mt-1.5 max-w-md text-sm leading-relaxed text-zinc-600">{children}</div>}
    </div>
  );
}

export function Skeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div role="status" aria-label="Loading" className="space-y-3">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="card p-5">
          <div className="skeleton h-4 w-1/3" />
          <div className="skeleton mt-3 h-3 w-4/5" />
          <div className="skeleton mt-4 h-9 w-full" />
        </div>
      ))}
    </div>
  );
}

// ── Messages ───────────────────────────────────────────────────────────────

const TONES = {
  green: "bg-emerald-50 text-emerald-800 ring-emerald-200",
  amber: "bg-amber-50 text-amber-800 ring-amber-200",
  red: "bg-red-50 text-red-800 ring-red-200",
  grey: "bg-zinc-100 text-zinc-600 ring-zinc-200",
  indigo: "bg-indigo-50 text-indigo-700 ring-indigo-200",
} as const;
export type Tone = keyof typeof TONES;

export function Badge({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <span className={`inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${TONES[tone]}`}>{children}</span>;
}

export function Alert({ tone = "red", children, actions }: { tone?: Tone; children: ReactNode; actions?: ReactNode }) {
  return (
    <div role={tone === "red" ? "alert" : "status"} className={`rise flex flex-wrap items-center justify-between gap-3 rounded-xl p-3.5 text-sm leading-relaxed ring-1 ring-inset ${TONES[tone]}`}>
      <div className="min-w-0">{children}</div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>
  );
}

/** Short confirmations at the bottom of the screen, announced to screen readers. */
export function useToast(): [ReactNode, (msg: string) => void] {
  const [msg, setMsg] = useState("");
  const timer = useRef<number | undefined>(undefined);
  const show = useCallback((m: string) => {
    setMsg(m);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setMsg(""), 3000);
  }, []);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  return [
    <div key="toast" role="status" aria-live="polite" className="pointer-events-none fixed inset-x-0 bottom-20 z-50 flex justify-center px-4 lg:bottom-6">
      {msg && <span className="rise rounded-full bg-zinc-900 px-4 py-2 text-sm font-medium text-white shadow-lg">{msg}</span>}
    </div>,
    show,
  ];
}

// ── Dialog (replaces window.confirm / prompt / alert) ──────────────────────

export function Dialog({ open, onClose, title, children }: { open: boolean; onClose: () => void; title: string; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (open && d && !d.open) d.showModal();
    if (!open && d?.open) d.close();
  }, [open]);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      onClose={onClose}
      onClick={(e) => e.target === ref.current && ref.current?.close()}
      className="card w-[min(28rem,calc(100vw-2rem))] p-0"
    >
      {open && (
        <div className="p-5">
          <div className="mb-3 flex items-start justify-between gap-3">
            <h2 className="text-base font-semibold text-zinc-900">{title}</h2>
            <IconButton icon="close" label="Close" onClick={() => ref.current?.close()} className="-mr-2 -mt-2" />
          </div>
          {children}
        </div>
      )}
    </dialog>
  );
}

type Ask = { title: string; body: ReactNode; action: string; run: () => Promise<string | void> | string | void };

/** ``ask({...})`` opens a confirmation; an error text returned by ``run`` stays
 * in the dialog instead of disappearing. */
export function useConfirm(): [ReactNode, (a: Ask) => void] {
  const [ask, setAsk] = useState<Ask | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function go() {
    if (!ask) return;
    setBusy(true);
    setError("");
    try {
      const problem = await ask.run();
      if (problem) setError(problem);
      else setAsk(null);
    } catch {
      setError("Could not reach the server.");
    } finally {
      setBusy(false);
    }
  }
  return [
    <Dialog key="confirm" open={ask !== null} onClose={() => setAsk(null)} title={ask?.title ?? ""}>
      <div className="text-sm leading-relaxed text-zinc-600">{ask?.body}</div>
      {error && <p role="alert" className="mt-3 text-sm text-red-700">{error}</p>}
      <div className="mt-5 flex justify-end gap-2">
        <Button onClick={() => setAsk(null)}>Keep it</Button>
        <Button variant="dangerSolid" busy={busy} onClick={() => void go()}>{ask?.action}</Button>
      </div>
    </Dialog>,
    (a) => {
      setError("");
      setAsk(a);
    },
  ];
}

// ── Form bits ──────────────────────────────────────────────────────────────

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="block text-sm">
      <span className="mb-1.5 block font-medium text-zinc-800">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-xs leading-relaxed text-zinc-500">{hint}</span>}
    </label>
  );
}

export function Slider({ label, value, min, max, step, onChange, format = (v) => v.toFixed(2), hint, disabled }: { label: string; value: number; min: number; max: number; step: number; onChange: (v: number) => void; format?: (v: number) => string; hint?: ReactNode; disabled?: boolean }) {
  return (
    <label className="block text-sm">
      <span className="flex items-baseline justify-between">
        <span className="font-medium text-zinc-800">{label}</span>
        <span className="tabular-nums text-zinc-600">{format(value)}</span>
      </span>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        disabled={disabled}
        aria-valuetext={format(value)}
        onChange={(e) => onChange(Number(e.target.value))}
        style={{ ["--fill" as string]: `${((value - min) / (max - min)) * 100}%` }}
        className="mt-2.5 block w-full"
      />
      {hint && <span className="mt-1.5 block text-xs leading-relaxed text-zinc-500">{hint}</span>}
    </label>
  );
}

/** Copy-to-clipboard button with real feedback. Never used for secrets. */
export function CopyButton({ text, label = "Copy", className = "" }: { text: string; label?: string; className?: string }) {
  const [state, setState] = useState<"" | "copied" | "failed">("");
  async function copy() {
    try {
      await copyText(text);
      setState("copied");
    } catch {
      setState("failed");
    }
    window.setTimeout(() => setState(""), 2000);
  }
  return (
    <Button size="sm" onClick={() => void copy()} aria-live="polite" className={className}>
      {state === "copied" ? "Copied" : state === "failed" ? "Copy failed — select the text" : label}
    </Button>
  );
}

/** The Clipboard API is missing on plain http: fall back to a hidden field. */
export async function copyText(text: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.cssText = "position:fixed;opacity:0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    if (!ok) throw new Error("copy blocked");
  }
}
