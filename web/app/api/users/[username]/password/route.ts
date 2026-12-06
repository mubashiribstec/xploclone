import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ username: string }> };

// POST {password}: admin resets anyone's; a member changes their own.
export async function POST(req: Request, ctx: Ctx) {
  const name = safeSegment((await ctx.params).username);
  if (!name) return NextResponse.json({ detail: "Bad username." }, { status: 400 });
  return proxyToApi(req, `/v1/users/${name}/password`, { method: "POST", perMin: 10 });
}
