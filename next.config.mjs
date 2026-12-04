/** @type {import('next').NextConfig} */
const nextConfig = {
  // Locally, proxy /api/* to the Python dev server. On Vercel the Python functions in /api are served natively.
  async rewrites() {
    if (process.env.VERCEL) return [];
    const target = process.env.API_ORIGIN || "http://127.0.0.1:8000";
    return [{ source: "/api/:path*", destination: `${target}/api/:path*` }];
  },
};

export default nextConfig;
