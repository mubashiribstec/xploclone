import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // The browser never talks to the GPU server directly; all API calls go
  // through app/api/* routes (server-side proxy with the API key).
  reactStrictMode: true,
  experimental: {
    // The proxy (proxy.ts) buffers request bodies and silently truncates
    // anything over 10 MB by default. Voice uploads are capped at 25 MB
    // (app/api/voices/[voiceId]/reference/route.ts, api/reference_upload.py).
    proxyClientMaxBodySize: "26mb",
  },
};

export default nextConfig;
