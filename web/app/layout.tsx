import type { Metadata, Viewport } from "next";
import { cookies } from "next/headers";
import type { ReactNode } from "react";
import "./globals.css";
import AppShell from "@/components/shell/AppShell";
import { SESSION_COOKIE, getSession } from "@/lib/web-auth";

// Each page folder sets its own title (layout.tsx next to it); before
// 2026-12-23 every browser tab said "XploClone — Generate".
export const metadata: Metadata = {
  title: { default: "XploClone", template: "%s · XploClone" },
  description: "Your own voice, in English and Urdu, on your own server.",
  robots: { index: false, follow: false },
};
export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#ffffff" },
    { media: "(prefers-color-scheme: dark)", color: "#171b22" },
  ],
};

// The shell is shown only when someone is signed in (proxy.ts gates every
// page; /login has no navigation).
export default async function RootLayout({ children }: { children: ReactNode }) {
  const jar = await cookies();
  const user = getSession(jar.get(SESSION_COOKIE)?.value);
  const theme = jar.get("xc_theme")?.value;
  return (
    <html lang="en" data-theme={theme === "dark" || theme === "light" ? theme : undefined} suppressHydrationWarning>
      <body className="min-h-screen text-zinc-900 antialiased">
        {user ? (
          <AppShell username={user.username} role={user.role}>{children}</AppShell>
        ) : (
          children
        )}
      </body>
    </html>
  );
}
