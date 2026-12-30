import type { NextConfig } from "next";

const backendApiUrl = process.env.BACKEND_API_URL ?? "http://127.0.0.1:8000";
const studioDistDir = process.env.GAME_AI_AGENT_STUDIO_NEXT_DIST_DIR?.replaceAll("\\", "/");

if (
  studioDistDir !== undefined
  && !/^\.next\/\.studio-lifecycle-[A-Za-z0-9-]+$/.test(studioDistDir)
) {
  throw new Error("GAME_AI_AGENT_STUDIO_NEXT_DIST_DIR must stay in a task-owned .next subdirectory.");
}

const nextConfig: NextConfig = {
  ...(studioDistDir ? {distDir: studioDistDir} : {}),
  devIndicators: false,
  allowedDevOrigins: ["127.0.0.1"],
  experimental: {
    proxyTimeout: 180_000,
  },
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: `${backendApiUrl}/api/:path*`,
      },
    ];
  },
};

export default nextConfig;
