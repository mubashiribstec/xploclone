import type { Metadata } from "next";
import { cookies } from "next/headers";
import "./globals.css";
import SiteNav from "@/components/SiteNav";
import { SESSION_COOKIE, getSession } from "@/lib/web-auth";

export const metadata: Metadata = {
  title: "XploClone — Generate",
  description: "Voice-cloning TTS: each person's own voice, English US/GB and Urdu.",
};

// Root layout: the nav is shown only when someone is signed in
// (the proxy gates every page, so an unauthenticated visitor never
// reaches a page — the nav is hidden on /login by this check).
export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const token = (await cookies()).get(SESSION_COOKIE)?.value;
  const user = getSession(token);
  const authed = user !== null;
  return (
    <html lang="en">
      <body className="min-h-screen bg-zinc-50 text-zinc-900 antialiased">
        {user && <SiteNav username={user.username} role={user.role} />}
        <div className="min-h-[calc(100vh-220px)]">{children}</div>
        {authed && (
          <footer className="border-t border-zinc-200 bg-white">
            <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-2 px-4 py-4 text-xs text-zinc-500">
              <span>
                XploClone v0.1.0 · Chatterbox (English) · OmniVoice (Urdu, optional)
              </span>
              <span>Each voice is used only by its own person, after their recorded consent.</span>
            </div>
          </footer>
        )}
      </body>
    </html>
  );
}
