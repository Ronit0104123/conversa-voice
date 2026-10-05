import type { NextConfig } from "next";
import path from "node:path";

const nextConfig: NextConfig = {
  // The repo sits inside a larger git checkout; pin the workspace root here.
  turbopack: { root: path.resolve(__dirname) },
};

export default nextConfig;
