/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // Static export: the wheel bundles out/ and FastAPI serves it.
  output: "export",
  trailingSlash: true
};

export default nextConfig;
