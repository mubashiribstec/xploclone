import { proxyToApi, safeSegment } from "@/lib/api-proxy";
import { NextResponse } from "next/server";

type Ctx = { params: Promise<{ pid: string }> };

function handler(method: "GET" | "PATCH" | "DELETE") {
  return async (req: Request, ctx: Ctx) => {
    const pid = safeSegment((await ctx.params).pid);
    if (!pid) return NextResponse.json({ detail: "Bad id." }, { status: 400 });
    return proxyToApi(req, `/v1/projects/${pid}`, { method });
  };
}
export const GET = handler("GET");
export const PATCH = handler("PATCH");
export const DELETE = handler("DELETE");
