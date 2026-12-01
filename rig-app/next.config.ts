import type { NextConfig } from "next";
const config: NextConfig = {
  distDir: process.env.RIG_NEXT_DIST_DIR || ".next",
  skipTrailingSlashRedirect: true,
  devIndicators: false,
};
export default config;
