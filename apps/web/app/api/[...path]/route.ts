import { proxyRequest } from '@/lib/server/api-proxy';
import { parseApiBaseUrl } from '@/lib/server/config';

// Read API_INTERNAL_URL on every request (not at build time), so one build can run against
// any API address. Responses are never cached by Next.js.
export const dynamic = 'force-dynamic';

let misconfigurationLogged = false;

async function handle(request: Request): Promise<Response> {
  const apiBase = parseApiBaseUrl(process.env.API_INTERNAL_URL, process.env.NODE_ENV);
  if (apiBase === null && !misconfigurationLogged) {
    misconfigurationLogged = true;
    // Never log the value itself: it may contain an internal host name.
    console.error('API_INTERNAL_URL is missing or invalid; the /api proxy returns 500.');
  }
  return proxyRequest(request, { apiBase });
}

export {
  handle as DELETE,
  handle as GET,
  handle as HEAD,
  handle as OPTIONS,
  handle as PATCH,
  handle as POST,
  handle as PUT,
};
