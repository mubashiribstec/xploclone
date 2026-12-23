import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // The browser never talks to the GPU server directly; all API calls go
  // through app/api/* routes (server-side proxy with the API key).
  reactStrictMode: true,
  poweredByHeader: false,
  experimental: {
    // proxy.ts buffers request bodies and silently TRUNCATES anything over
    // this (10 MB by default). It must stay above every upload cap: a take is
    // up to 40 MB (api/takes.py). Call recordings (up to 200 MB) skip the
    // proxy altogether (proxy.ts matcher). Found 2026-12-23: with 26 MB here,
    // the last third of a 40 MB call was dropped without a word.
    proxyClientMaxBodySize: "48mb",
  },
};

export default nextConfig;
