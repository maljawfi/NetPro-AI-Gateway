/** @type {import('next').NextConfig} */
const GATEWAY_URL =
  process.env.GATEWAY_INTERNAL_URL ||
  process.env.NEXT_PUBLIC_GATEWAY_URL ||
  "http://127.0.0.1:8787";

const nextConfig = {
  reactStrictMode: true,
  async headers() {
    return [
      {
        source: "/v1/:path*",
        headers: [
          { key: "Cache-Control", value: "no-cache, no-transform" },
          { key: "X-Accel-Buffering", value: "no" },
        ],
      },
      {
        source: "/api/:path*",
        headers: [
          { key: "Cache-Control", value: "no-cache, no-transform" },
          { key: "X-Accel-Buffering", value: "no" },
        ],
      },
    ];
  },
  async rewrites() {
    return [
      {
        source: "/api/gateway/:path*",
        destination: `${GATEWAY_URL}/api/:path*`,
      },
      {
        source: "/api/:path*",
        destination: `${GATEWAY_URL}/api/:path*`,
      },
      {
        source: "/v1/:path*",
        destination: `${GATEWAY_URL}/v1/:path*`,
      },
    ];
  },
};

export default nextConfig;
