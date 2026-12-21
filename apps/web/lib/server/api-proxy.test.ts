// @vitest-environment node
import { describe, expect, it, vi } from 'vitest';

import { filterHeaders, proxyRequest, resolveUpstream } from './api-proxy';

const BASE = new URL('http://api.internal:8000');

describe('resolveUpstream', () => {
  it.each([
    ['/api/v1/version', '', 'http://api.internal:8000/api/v1/version'],
    [
      '/api/v1/standings/2024',
      '?round=3',
      'http://api.internal:8000/api/v1/standings/2024?round=3',
    ],
    ['/api/health/ready', '', 'http://api.internal:8000/health/ready'],
    ['/api/health/live', '', 'http://api.internal:8000/health/live'],
  ])('maps %s%s', (pathname, search, expected) => {
    expect(resolveUpstream(pathname, search, BASE)?.href).toBe(expected);
  });

  it.each([
    '/api/v1',
    '/api/v1/',
    '/api/health',
    '/api/health/other',
    '/api/health/ready/extra',
    '/api/docs',
    '/api/openapi.json',
    '/api/v2/version',
    '/health/ready',
    '/api/v1/../../health/ready',
    '/api/v1/./version',
    '/api/v1//version',
    '/api/v1/%2e%2e/health',
    '/api/v1/a%2Fb',
    '/api/v1/a%5cb',
    '/api/v1/a\\b',
  ])('rejects %s', (pathname) => {
    expect(resolveUpstream(pathname, '', BASE)).toBeNull();
  });
});

describe('filterHeaders', () => {
  it('keeps only allowlisted headers', () => {
    const source = new Headers({ accept: 'application/json', cookie: 'session=1', 'x-other': '1' });
    const result = filterHeaders(source, ['accept', 'authorization']);
    expect([...result.keys()]).toEqual(['accept']);
  });
});

function upstreamResponse(body: unknown, status: number, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json', ...headers },
  });
}

describe('proxyRequest', () => {
  it('forwards allowlisted headers and relays the upstream response', async () => {
    const fetchImpl = vi.fn<typeof fetch>(() =>
      Promise.resolve(
        upstreamResponse({ status: 'ready' }, 200, {
          'x-request-id': 'up-1',
          'set-cookie': 'a=1',
          server: 'uvicorn',
        }),
      ),
    );
    const request = new Request('http://web.test/api/health/ready', {
      headers: { accept: 'application/json', cookie: 'session=1', authorization: 'Bearer x' },
    });
    const response = await proxyRequest(request, { apiBase: BASE, fetchImpl });

    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ status: 'ready' });
    expect(response.headers.get('x-request-id')).toBe('up-1');
    expect(response.headers.get('set-cookie')).toBeNull();
    expect(response.headers.get('server')).toBeNull();

    const [url, init] = fetchImpl.mock.calls[0] ?? [];
    expect(String(url)).toBe('http://api.internal:8000/health/ready');
    const sent = new Headers(init?.headers);
    expect(sent.get('accept')).toBe('application/json');
    expect(sent.get('cookie')).toBeNull();
    expect(sent.get('authorization')).toBeNull();
    expect(sent.get('x-request-id')).toMatch(/^[0-9a-f]{32}$/);
  });

  it('passes a 503 not_ready response through unchanged', async () => {
    const fetchImpl = vi.fn<typeof fetch>(() =>
      Promise.resolve(upstreamResponse({ status: 'not_ready' }, 503)),
    );
    const response = await proxyRequest(new Request('http://web.test/api/health/ready'), {
      apiBase: BASE,
      fetchImpl,
    });
    expect(response.status).toBe(503);
    expect(await response.json()).toEqual({ status: 'not_ready' });
  });

  it('preserves the query string and a valid inbound request id', async () => {
    const fetchImpl = vi.fn<typeof fetch>(() => Promise.resolve(upstreamResponse({}, 200)));
    const request = new Request('http://web.test/api/v1/version?x=1', {
      headers: { 'x-request-id': 'abc-123' },
    });
    const response = await proxyRequest(request, { apiBase: BASE, fetchImpl });
    const [url, init] = fetchImpl.mock.calls[0] ?? [];
    expect(String(url)).toBe('http://api.internal:8000/api/v1/version?x=1');
    expect(new Headers(init?.headers).get('x-request-id')).toBe('abc-123');
    expect(response.headers.get('x-request-id')).toBe('abc-123');
  });

  it('replaces an invalid inbound request id', async () => {
    const fetchImpl = vi.fn<typeof fetch>(() => Promise.resolve(upstreamResponse({}, 200)));
    const request = new Request('http://web.test/api/v1/version', {
      headers: { 'x-request-id': 'bad id with spaces' },
    });
    await proxyRequest(request, { apiBase: BASE, fetchImpl });
    const [, init] = fetchImpl.mock.calls[0] ?? [];
    expect(new Headers(init?.headers).get('x-request-id')).toMatch(/^[0-9a-f]{32}$/);
  });

  it('returns no body for HEAD', async () => {
    const fetchImpl = vi.fn<typeof fetch>(() =>
      Promise.resolve(upstreamResponse({ status: 'ok' }, 200)),
    );
    const response = await proxyRequest(
      new Request('http://web.test/api/health/live', { method: 'HEAD' }),
      { apiBase: BASE, fetchImpl },
    );
    expect(response.status).toBe(200);
    expect(response.body).toBeNull();
    expect(fetchImpl.mock.calls[0]?.[1]?.method).toBe('HEAD');
  });

  it.each(['POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'])('rejects %s with 405', async (method) => {
    const fetchImpl = vi.fn<typeof fetch>();
    const response = await proxyRequest(new Request('http://web.test/api/v1/version', { method }), {
      apiBase: BASE,
      fetchImpl,
    });
    expect(response.status).toBe(405);
    expect(response.headers.get('allow')).toBe('GET, HEAD');
    expect(response.headers.get('content-type')).toBe('application/problem+json');
    expect(await response.json()).toMatchObject({ code: 'METHOD_NOT_ALLOWED', status: 405 });
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it('returns a 404 problem for paths outside the allowlist', async () => {
    const fetchImpl = vi.fn<typeof fetch>();
    const response = await proxyRequest(new Request('http://web.test/api/openapi.json?x=1'), {
      apiBase: BASE,
      fetchImpl,
    });
    expect(response.status).toBe(404);
    expect(await response.json()).toMatchObject({
      type: 'about:blank',
      title: 'Not Found',
      code: 'NOT_FOUND',
      instance: '/api/openapi.json',
    });
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it('returns 500 when the API address is not configured', async () => {
    const response = await proxyRequest(new Request('http://web.test/api/health/ready'), {
      apiBase: null,
    });
    expect(response.status).toBe(500);
    const body = (await response.json()) as Record<string, unknown>;
    expect(body.code).toBe('PROXY_MISCONFIGURED');
    expect(body.request_id).toBe(response.headers.get('x-request-id'));
  });

  it('returns 502 when the API is unreachable', async () => {
    const fetchImpl = vi.fn<typeof fetch>(() => Promise.reject(new TypeError('fetch failed')));
    const response = await proxyRequest(new Request('http://web.test/api/health/ready'), {
      apiBase: BASE,
      fetchImpl,
    });
    expect(response.status).toBe(502);
    expect(await response.json()).toMatchObject({ code: 'UPSTREAM_UNAVAILABLE', status: 502 });
  });

  it.each([301, 307, 308])('turns an upstream %i redirect into a 502 problem', async (status) => {
    const fetchImpl = vi.fn<typeof fetch>(() =>
      Promise.resolve(
        new Response(null, {
          status,
          headers: { location: 'http://api.internal:8000/api/v1/version' },
        }),
      ),
    );
    const response = await proxyRequest(new Request('http://web.test/api/v1/version'), {
      apiBase: BASE,
      fetchImpl,
    });
    expect(response.status).toBe(502);
    expect(response.headers.get('location')).toBeNull();
    expect(await response.json()).toMatchObject({ code: 'UPSTREAM_UNAVAILABLE' });
  });

  it('relays a 304 Not Modified response', async () => {
    const fetchImpl = vi.fn<typeof fetch>(() =>
      Promise.resolve(new Response(null, { status: 304, headers: { etag: '"v1"' } })),
    );
    const response = await proxyRequest(
      new Request('http://web.test/api/v1/version', { headers: { 'if-none-match': '"v1"' } }),
      { apiBase: BASE, fetchImpl },
    );
    expect(response.status).toBe(304);
    expect(response.headers.get('etag')).toBe('"v1"');
  });

  it('rejects HEAD outside the health probes with 405 and Allow: GET', async () => {
    const fetchImpl = vi.fn<typeof fetch>();
    const response = await proxyRequest(
      new Request('http://web.test/api/v1/version', { method: 'HEAD' }),
      { apiBase: BASE, fetchImpl },
    );
    expect(response.status).toBe(405);
    expect(response.headers.get('allow')).toBe('GET');
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it('locks proxied responses down with a sandbox CSP and nosniff', async () => {
    const fetchImpl = vi.fn<typeof fetch>(() =>
      Promise.resolve(
        upstreamResponse({ status: 'ready' }, 200, {
          'content-type': 'application/json; charset=utf-8',
        }),
      ),
    );
    const response = await proxyRequest(new Request('http://web.test/api/health/ready'), {
      apiBase: BASE,
      fetchImpl,
    });
    expect(response.status).toBe(200);
    expect(response.headers.get('content-security-policy')).toBe(
      "default-src 'none'; frame-ancestors 'none'; sandbox",
    );
    expect(response.headers.get('x-content-type-options')).toBe('nosniff');
    expect(await response.json()).toEqual({ status: 'ready' });

    const problem = await proxyRequest(new Request('http://web.test/api/nope'), {
      apiBase: BASE,
      fetchImpl,
    });
    expect(problem.headers.get('content-security-policy')).toContain('sandbox');
    expect(problem.headers.get('x-content-type-options')).toBe('nosniff');
  });

  it.each([['text/html; charset=utf-8'], ['text/plain'], [null]])(
    'refuses an upstream body with content type %s (502)',
    async (contentType) => {
      const headers = new Headers();
      if (contentType !== null) {
        headers.set('content-type', contentType);
      }
      const fetchImpl = vi.fn<typeof fetch>(() =>
        Promise.resolve(new Response('<script>alert(1)</script>', { status: 200, headers })),
      );
      const response = await proxyRequest(new Request('http://web.test/api/v1/version'), {
        apiBase: BASE,
        fetchImpl,
      });
      expect(response.status).toBe(502);
      expect(response.headers.get('content-type')).toBe('application/problem+json');
      expect(await response.json()).toMatchObject({ code: 'UPSTREAM_UNAVAILABLE' });
    },
  );

  it('refuses an upstream body larger than the cap (502)', async () => {
    const fetchImpl = vi.fn<typeof fetch>(() =>
      Promise.resolve(upstreamResponse({ data: 'x'.repeat(64) }, 200)),
    );
    const response = await proxyRequest(new Request('http://web.test/api/v1/version'), {
      apiBase: BASE,
      fetchImpl,
      maxBodyBytes: 32,
    });
    expect(response.status).toBe(502);
    expect(await response.json()).toMatchObject({ code: 'UPSTREAM_UNAVAILABLE' });
  });

  it('returns 504 when the body does not finish in time', async () => {
    const fetchImpl = vi.fn<typeof fetch>((_input, init) => {
      const stream = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(new TextEncoder().encode('{"status":'));
          init?.signal?.addEventListener('abort', () => controller.error(init.signal?.reason));
        },
      });
      return Promise.resolve(
        new Response(stream, { status: 200, headers: { 'content-type': 'application/json' } }),
      );
    });
    const response = await proxyRequest(new Request('http://web.test/api/v1/version'), {
      apiBase: BASE,
      fetchImpl,
      timeoutMs: 20,
    });
    expect(response.status).toBe(504);
    expect(await response.json()).toMatchObject({ code: 'UPSTREAM_TIMEOUT' });
  });

  it('returns 502 when the body stream fails', async () => {
    const fetchImpl = vi.fn<typeof fetch>(() => {
      const stream = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.error(new TypeError('terminated'));
        },
      });
      return Promise.resolve(
        new Response(stream, { status: 200, headers: { 'content-type': 'application/json' } }),
      );
    });
    const response = await proxyRequest(new Request('http://web.test/api/v1/version'), {
      apiBase: BASE,
      fetchImpl,
    });
    expect(response.status).toBe(502);
  });

  it('returns 504 when the API does not answer in time', async () => {
    const fetchImpl = vi.fn<typeof fetch>(
      (_input, init) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(init.signal?.reason));
        }),
    );
    const response = await proxyRequest(new Request('http://web.test/api/health/ready'), {
      apiBase: BASE,
      fetchImpl,
      timeoutMs: 20,
    });
    expect(response.status).toBe(504);
    expect(await response.json()).toMatchObject({ code: 'UPSTREAM_TIMEOUT', status: 504 });
  });
});
