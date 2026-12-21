import { describe, expect, expectTypeOf, it } from 'vitest';

import { createApiClient, isProblemDetails, type paths, type ProblemDetails } from './index';

const problem: ProblemDetails = {
  type: 'about:blank',
  title: 'Service Unavailable',
  status: 503,
  detail: 'The upstream API is unreachable.',
  instance: '/api/health/ready',
  code: 'UPSTREAM_UNAVAILABLE',
  request_id: 'abc123',
};

function jsonResponse(body: unknown, status: number, contentType = 'application/json'): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': contentType } });
}

describe('isProblemDetails', () => {
  it('accepts a complete problem document', () => {
    expect(isProblemDetails(problem)).toBe(true);
  });

  it.each([
    ['null', null],
    ['a string', 'boom'],
    ['a readiness body', { status: 'not_ready' }],
    ['a problem without request_id', { ...problem, request_id: undefined }],
    ['a problem with a string status', { ...problem, status: '503' }],
  ])('rejects %s', (_label, value) => {
    expect(isProblemDetails(value)).toBe(false);
  });
});

describe('createApiClient', () => {
  it('returns typed data for a ready API', async () => {
    const client = createApiClient({
      baseUrl: 'http://api.test',
      fetch: () => Promise.resolve(jsonResponse({ status: 'ready' }, 200)),
    });
    const { data, error, response } = await client.GET('/health/ready');
    expect(response.status).toBe(200);
    expect(error).toBeUndefined();
    expect(data).toEqual({ status: 'ready' });
  });

  it('returns the not_ready body as a typed error on 503', async () => {
    const client = createApiClient({
      baseUrl: 'http://api.test',
      fetch: () => Promise.resolve(jsonResponse({ status: 'not_ready' }, 503)),
    });
    const { data, error, response } = await client.GET('/health/ready');
    expect(response.status).toBe(503);
    expect(data).toBeUndefined();
    expect(error).toEqual({ status: 'not_ready' });
  });

  it('surfaces problem+json error bodies', async () => {
    const client = createApiClient({
      baseUrl: 'http://api.test',
      fetch: () => Promise.resolve(jsonResponse(problem, 502, 'application/problem+json')),
    });
    const { error } = await client.GET('/api/v1/version');
    expect(isProblemDetails(error)).toBe(true);
  });

  it('requests the path from the OpenAPI document', async () => {
    let requested = '';
    const client = createApiClient({
      baseUrl: 'http://api.test',
      fetch: (input: Request) => {
        requested = input.url;
        return Promise.resolve(
          jsonResponse({ service: 'futverso-api', version: '0.1.0', commit: 'unknown' }, 200),
        );
      },
    });
    const { data } = await client.GET('/api/v1/version');
    expect(requested).toBe('http://api.test/api/v1/version');
    expect(data?.service).toBe('futverso-api');
  });
});

describe('generated types', () => {
  it('describe the health and version operations', () => {
    expectTypeOf<paths['/health/ready']['get']>().not.toBeNever();
    expectTypeOf<paths['/api/v1/version']['get']>().not.toBeNever();
    expectTypeOf<ProblemDetails['request_id']>().toEqualTypeOf<string>();
  });
});
