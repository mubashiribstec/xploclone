import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import type { ReactNode } from "react";
import { Badge, Card, CopyButton, Disclosure, Page } from "@/components/ui";
import { SESSION_COOKIE, getSession } from "@/lib/web-auth";

// API (owner only): how your own programs call this server, and how to change
// its keys. Keys live in .env; no value is ever shown here.

const ADDRESS = "http://127.0.0.1:8000";
const curl = (path: string, body: string, out: string) => `curl -X POST ${ADDRESS}${path} \\
  -H "Authorization: Bearer $XPLOCLONE_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '${body}' \\
  --output ${out}`;
const EXAMPLES: [string, string][] = [
  ["Speak a text, get an MP3", curl("/v1/tts", '{"voice_id":"mubashir-en-gb","text":"Hello, thank you for calling.","format":"mp3"}', "hello.mp3")],
  ["Slower, with a pause", curl("/v1/tts", '{"voice_id":"mubashir-en-gb","text":"Welcome. [pause 1s] Let us begin.","speed":0.9}', "welcome.wav")],
];
const Code = ({ children }: { children: ReactNode }) => <code className="break-words rounded bg-zinc-100 px-1.5 py-0.5 text-[0.85em]">{children}</code>;

export default async function ApiPage() {
  if (getSession((await cookies()).get(SESSION_COOKIE)?.value)?.role !== "admin") redirect("/");
  const rows: [string, boolean][] = [
    ["API key", Boolean(process.env.XPLOCLONE_API_KEY)],
    ["Owner password", Boolean(process.env.XPLOCLONE_WEB_PASSWORD_HASH)],
    ["Session secret", Boolean(process.env.XPLOCLONE_WEB_SESSION_SECRET)],
  ];
  return (
    <Page narrow title="API" intro="Use your voice from your own programs.">
      <div className="space-y-5">
        {EXAMPLES.map(([title, code]) => (
          <Card key={title} title={title} aside={<CopyButton text={code} />}>
            <pre className="console overflow-x-auto rounded-xl p-4 text-xs leading-relaxed">{code}</pre>
          </Card>
        ))}
        <p className="text-sm leading-relaxed text-zinc-600">
          The address works on the server itself; it is not open to your network. <Code>$XPLOCLONE_API_KEY</Code> is in the <Code>.env</Code> file there. Limits: 60 requests a minute per key, one generation at a time per language. All endpoints are in <Code>docs/API.md</Code>.
        </p>
        <Card title="Keys">
          <ul className="divide-y divide-zinc-200">
            {rows.map(([name, set]) => (
              <li key={name} className="flex items-center justify-between py-2.5 text-sm first:pt-0">
                {name}
                <Badge tone={set ? "green" : "red"}>{set ? "Set" : "Missing"}</Badge>
              </li>
            ))}
          </ul>
          <div className="mt-2 border-t border-zinc-200 pt-2">
            <Disclosure title="Change the API key">
              <ol className="list-decimal space-y-2 pl-5 text-sm leading-relaxed text-zinc-600">
                <li>Make a new key: <Code>python3 -c &quot;import secrets; print(secrets.token_hex(32))&quot;</Code></li>
                <li>Make its hash: <Code>python3 -c &quot;import hashlib; print(hashlib.sha256(b&apos;YOUR_KEY&apos;).hexdigest())&quot;</Code></li>
                <li>Put them in <Code>.env</Code> as <Code>XPLOCLONE_API_KEY</Code> and <Code>XPLOCLONE_API_KEY_HASH</Code>.</li>
                <li>Run your install command again. The old key stops working at once.</li>
              </ol>
            </Disclosure>
            <Disclosure title="Change the owner password">
              <p className="text-sm text-zinc-600">On the server: <Code>bash install.sh --reset-password</Code></p>
            </Disclosure>
          </div>
        </Card>
      </div>
    </Page>
  );
}
