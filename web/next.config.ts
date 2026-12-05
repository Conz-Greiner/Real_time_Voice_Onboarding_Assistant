import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // The worklet is served as a static asset; no bundling or parsing needed.
  // (Files under public/ are already excluded from the module graph.)
  eslint: {
    ignoreDuringBuilds: true,
  },
};

export default nextConfig;
