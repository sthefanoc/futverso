import { describe, expect, it, vi } from 'vitest';

import { createBrowserApiClient } from './browser-client';

function stubFetch() {
  const fetchMock = vi.fn<typeof fetch>(() =>
    Promise.resolve(
      new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } }),
    ),
  );
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function requestedUrl(fetchMock: ReturnType<typeof stubFetch>): string {
  const input = fetchMock.mock.calls[0]?.[0];
  return input instanceof Request ? input.url : String(input);
}

describe('createBrowserApiClient', () => {
  it('routes health probes through the same-origin /api proxy', async () => {
    const fetchMock = stubFetch();
    await createBrowserApiClient('http://web.test').GET('/health/ready');
    expect(requestedUrl(fetchMock)).toBe('http://web.test/api/health/ready');
    vi.unstubAllGlobals();
  });

  it('leaves /api/v1 paths unchanged', async () => {
    const fetchMock = stubFetch();
    await createBrowserApiClient('http://web.test').GET('/api/v1/version');
    expect(requestedUrl(fetchMock)).toBe('http://web.test/api/v1/version');
    vi.unstubAllGlobals();
  });

  it('defaults to the page origin', async () => {
    const fetchMock = stubFetch();
    await createBrowserApiClient().GET('/api/v1/version');
    expect(requestedUrl(fetchMock)).toBe(`${window.location.origin}/api/v1/version`);
    vi.unstubAllGlobals();
  });
});
