import path from "node:path";
import type { NextConfig } from "next";

// Where the Next.js server forwards /api/* (server-side only; never sent to the browser).
// The browser always calls the same origin, so session cookies stay first-party and no
// CORS is needed. In production Nginx routes /api to FastAPI directly (Phase 8).
const API_INTERNAL_URL = process.env.API_INTERNAL_URL ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  // Self-contained server in .next/standalone for the Docker image (frontend/Dockerfile).
  output: "standalone",
  poweredByHeader: false,
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    // Pin the root so lockfiles outside the repo are never picked up.
    root: path.resolve(__dirname),
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async redirects() {
    return [{ source: "/", destination: "/dashboard", permanent: false }];
  },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_INTERNAL_URL}/api/:path*` }];
  },
};

export default nextConfig;
