import { createApiClient, type ApiClient, type Middleware } from '@futverso/api-client';

/**
 * The API serves health probes at the root (/health/*) and versioned routes under
 * /api/v1. In the browser every call goes to the same-origin proxy under /api, so the
 * health paths are rewritten; /api/v1/* is already under /api and passes unchanged.
 */
export const sameOriginHealthMiddleware: Middleware = {
  onRequest({ request }) {
    const url = new URL(request.url);
    if (!url.pathname.startsWith('/health/')) {
      return undefined;
    }
    url.pathname = `/api${url.pathname}`;
    return new Request(url, request);
  },
};

/** Creates a client bound to the page's origin (call only in the browser). */
export function createBrowserApiClient(origin: string = window.location.origin): ApiClient {
  const client = createApiClient({ baseUrl: origin });
  client.use(sameOriginHealthMiddleware);
  return client;
}
