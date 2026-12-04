/** @type {import('next').NextConfig} */
const nextConfig = {
  // Embedding a large upload can take minutes; the default 30 s dev-proxy timeout turns that into an opaque 500.
  experimental: { proxyTimeout: 300_000 },
  // Locally, proxy /api/* to the Python dev server. On Vercel the Python functions in /api are served natively.
  async rewrites() {
    if (process.env.VERCEL) return [];
    const target = process.env.API_ORIGIN || "http://127.0.0.1:8000";
    return [{ source: "/api/:path*", destination: `${target}/api/:path*` }];
  },
};

export default nextConfig;
