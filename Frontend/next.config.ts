import type { NextConfig } from "next";

// Turbopack is default in Next.js 16 but has a panic bug on Windows.
// The dev script uses --webpack to opt out. No config changes needed.
const nextConfig: NextConfig = {};

export default nextConfig;
