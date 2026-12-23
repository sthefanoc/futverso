import { fileURLToPath } from 'node:url';

import type { NextConfig } from 'next';

const isDev = process.env.NODE_ENV === 'development';

// Baseline Content Security Policy. 'unsafe-inline' scripts are required by Next.js
// hydration without a per-request nonce; a nonce-based policy would force dynamic
// rendering of every page and is tracked as technical debt (ADR-004). Development adds
// 'unsafe-eval' and WebSocket connections for React Refresh.
const contentSecurityPolicy = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${isDev ? " 'unsafe-eval'" : ''}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "font-src 'self'",
  `connect-src 'self'${isDev ? ' ws:' : ''}`,
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join('; ');

const securityHeaders = [
  { key: 'Content-Security-Policy', value: contentSecurityPolicy },
  { key: 'X-Content-Type-Options', value: 'nosniff' },
  { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
  { key: 'X-Frame-Options', value: 'DENY' },
  { key: 'Permissions-Policy', value: 'camera=(), microphone=(), geolocation=()' },
];

// Responses under /api are JSON from the proxy, never documents. Next.js applies the
// headers below over the Route Handler's own, and for the same key the last matching
// entry wins, so /api gets this policy instead of the page policy. It also covers
// framework error responses on /api (ADR-004).
const apiContentSecurityPolicy = "default-src 'none'; frame-ancestors 'none'; sandbox";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  // Self-contained server (.next/standalone) for the container image (ADR-015). Tracing
  // starts at the repository root so the workspace package (@futverso/api-client) and the
  // hoisted pnpm store are included.
  output: 'standalone',
  outputFileTracingRoot: fileURLToPath(new URL('../..', import.meta.url)),
  // The generated client is consumed as TypeScript source (no build step).
  transpilePackages: ['@futverso/api-client'],
  // No rewrites: they are serialized at build time, so the API address could not change
  // at runtime. The same-origin proxy is a Route Handler (app/api/[...path]/route.ts).
  headers() {
    return Promise.resolve([
      { source: '/:path*', headers: securityHeaders },
      {
        source: '/api/:path*',
        headers: [{ key: 'Content-Security-Policy', value: apiContentSecurityPolicy }],
      },
    ]);
  },
};

export default nextConfig;
