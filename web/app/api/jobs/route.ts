import { proxyToApi } from "@/lib/api-proxy";

// GET: the logged-in person's running jobs (a reloaded page resumes them).
export async function GET(req: Request) {
  return proxyToApi(req, "/v1/jobs");
}
