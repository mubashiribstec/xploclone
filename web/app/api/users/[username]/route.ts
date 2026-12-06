import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ username: string }> };

// DELETE: remove a login AND its voices, recordings and generated audio.
export async function DELETE(req: Request, ctx: Ctx) {
  const name = safeSegment((await ctx.params).username);
  if (!name) return NextResponse.json({ detail: "Bad username." }, { status: 400 });
  return proxyToApi(req, `/v1/users/${name}`, { method: "DELETE", perMin: 20 });
}
