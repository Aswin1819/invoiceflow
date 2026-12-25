/** @type {import('next').NextConfig} */
const nextConfig = {
  // Runs effects twice in dev to surface side-effect bugs early.
  reactStrictMode: true,
  turbopack: {
    rules: {
      "*.css": { loaders: ["@tailwindcss/turbopack"] },
    },
  },
};

export default nextConfig;
