import { proxyToApi } from "@/lib/api-proxy";

// Logins for the people testing with the owner — admin only (the API checks).
export async function GET(req: Request) {
  return proxyToApi(req, "/v1/users");
}

export async function POST(req: Request) {
  return proxyToApi(req, "/v1/users", { method: "POST", perMin: 20 });
}
