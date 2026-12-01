import type { NextConfig } from "next";
import { pipelineOrigin } from "./lib/pipeline-origin";
const config: NextConfig = {
  distDir: process.env.RIG_NEXT_DIST_DIR || ".next",
  skipTrailingSlashRedirect: true,
  devIndicators: false,
  async rewrites() {
    const base = pipelineOrigin();
    return base.protocol === "https:" ? [
      {source:"/media/access/:path*", destination:`${base.origin}/access/:path*`},
    ] : [];
  },
};
export default config;
