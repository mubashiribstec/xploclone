import { proxyToApi } from "@/lib/api-proxy";

// Studio: your scripts (api/projects.py).
export const GET = (req: Request) => proxyToApi(req, "/v1/projects");
export const POST = (req: Request) => proxyToApi(req, "/v1/projects", { method: "POST", perMin: 30 });
