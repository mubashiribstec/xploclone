import { NextResponse } from "next/server";
import { proxyToApi, safeSegment } from "@/lib/api-proxy";

type Ctx = { params: Promise<{ itemId: string }> };

// PATCH {rating: -1|0|1}: rate a generation. DELETE: remove it.
export async function PATCH(req: Request, ctx: Ctx) {
  const id = safeSegment((await ctx.params).itemId);
  if (!id) return NextResponse.json({ detail: "Bad id." }, { status: 400 });
  return proxyToApi(req, `/v1/library/${id}`, { method: "PATCH" });
}

export async function DELETE(req: Request, ctx: Ctx) {
  const id = safeSegment((await ctx.params).itemId);
  if (!id) return NextResponse.json({ detail: "Bad id." }, { status: 400 });
  return proxyToApi(req, `/v1/library/${id}`, { method: "DELETE" });
}
