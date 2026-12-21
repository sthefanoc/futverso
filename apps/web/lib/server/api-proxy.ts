// Same-origin, read-only proxy from the web app to the FastAPI service.
//
// Transport only: it maps an allowlist of paths, filters headers in both directions and
// turns transport failures into Problem Details. It holds no business rules (ADR-004).

export const PROXY_TIMEOUT_MS = 5000;

const ALLOWED_METHODS = ['GET', 'HEAD'] as const;
const FORWARDED_REQUEST_HEADERS = ['accept', 'accept-language', 'if-none-match', 'x-request-id'];
const RETURNED_RESPONSE_HEADERS = [
  'content-type',
  'cache-control',
  'etag',
  'retry-after',
  'x-request-id',
];
const HEALTH_PROBES = new Set(['live', 'ready']);
const REQUEST_ID_PATTERN = /^[A-Za-z0-9._-]{1,128}$/;
const UNSAFE_SEGMENT = /%2f|%5c|%2e|\\/i;

export type ProblemCode =
  | 'NOT_FOUND'
  | 'METHOD_NOT_ALLOWED'
  | 'UPSTREAM_UNAVAILABLE'
  | 'UPSTREAM_TIMEOUT'
  | 'PROXY_MISCONFIGURED';

const PROBLEMS: Record<ProblemCode, { status: number; title: string; detail: string }> = {
  NOT_FOUND: { status: 404, title: 'Not Found', detail: 'Resource not found.' },
  METHOD_NOT_ALLOWED: {
    status: 405,
    title: 'Method Not Allowed',
    detail: 'Only GET and HEAD are proxied.',
  },
  UPSTREAM_UNAVAILABLE: {
    status: 502,
    title: 'Bad Gateway',
    detail: 'The API could not be reached.',
  },
  UPSTREAM_TIMEOUT: {
    status: 504,
    title: 'Gateway Timeout',
    detail: 'The API did not respond in time.',
  },
  PROXY_MISCONFIGURED: {
    status: 500,
    title: 'Internal Server Error',
    detail: 'The web server is not configured to reach the API.',
  },
};

/**
 * Maps a web-origin path to the upstream API URL, or returns null when the path is not
 * proxied. `pathname` is the raw (still percent-encoded) request path.
 *
 *   /api/v1/<rest>              -> <base>/api/v1/<rest>
 *   /api/health/live|ready      -> <base>/health/live|ready
 */
export function resolveUpstream(pathname: string, search: string, base: URL): URL | null {
  if (!pathname.startsWith('/api/')) {
    return null;
  }
  const segments = pathname.slice('/api/'.length).split('/');
  const unsafe = segments.some(
    (segment) =>
      segment === '' || segment === '.' || segment === '..' || UNSAFE_SEGMENT.test(segment),
  );
  if (unsafe) {
    return null;
  }
  let upstreamPath: string;
  const [head, ...rest] = segments;
  if (head === 'v1' && rest.length > 0) {
    upstreamPath = `/api/v1/${rest.join('/')}`;
  } else if (head === 'health' && rest.length === 1 && HEALTH_PROBES.has(rest[0] ?? '')) {
    upstreamPath = `/health/${rest[0]}`;
  } else {
    return null;
  }
  const url = new URL(upstreamPath, base);
  url.search = search;
  return url;
}

/** Copies only the allowlisted headers. */
export function filterHeaders(source: Headers, allowed: readonly string[]): Headers {
  const result = new Headers();
  for (const name of allowed) {
    const value = source.get(name);
    if (value !== null) {
      result.set(name, value);
    }
  }
  return result;
}

function newRequestId(): string {
  return crypto.randomUUID().replaceAll('-', '');
}

function inboundRequestId(headers: Headers): string | null {
  const value = headers.get('x-request-id');
  return value !== null && REQUEST_ID_PATTERN.test(value) ? value : null;
}

export function problemResponse(
  code: ProblemCode,
  instance: string,
  requestId: string,
  extraHeaders: Record<string, string> = {},
): Response {
  const { status, title, detail } = PROBLEMS[code];
  const body = {
    type: 'about:blank',
    title,
    status,
    detail,
    instance,
    code,
    request_id: requestId,
  };
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      'content-type': 'application/problem+json',
      'cache-control': 'no-store',
      'x-request-id': requestId,
      ...extraHeaders,
    },
  });
}

export interface ProxyOptions {
  apiBase: URL | null;
  fetchImpl?: typeof fetch;
  timeoutMs?: number;
}

/** Forwards an allowlisted read request to the API and relays the response. */
export async function proxyRequest(request: Request, options: ProxyOptions): Promise<Response> {
  const { apiBase, fetchImpl = fetch, timeoutMs = PROXY_TIMEOUT_MS } = options;
  const url = new URL(request.url);
  const requestId = inboundRequestId(request.headers) ?? newRequestId();
  const instance = url.pathname;

  if (!(ALLOWED_METHODS as readonly string[]).includes(request.method)) {
    return problemResponse('METHOD_NOT_ALLOWED', instance, requestId, {
      allow: ALLOWED_METHODS.join(', '),
    });
  }
  if (apiBase === null) {
    return problemResponse('PROXY_MISCONFIGURED', instance, requestId);
  }
  const upstream = resolveUpstream(url.pathname, url.search, apiBase);
  if (upstream === null) {
    return problemResponse('NOT_FOUND', instance, requestId);
  }

  const headers = filterHeaders(request.headers, FORWARDED_REQUEST_HEADERS);
  headers.set('x-request-id', requestId);

  let response: Response;
  try {
    response = await fetchImpl(upstream, {
      method: request.method,
      headers,
      cache: 'no-store',
      redirect: 'manual',
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (error) {
    const timedOut = error instanceof DOMException && error.name === 'TimeoutError';
    return problemResponse(
      timedOut ? 'UPSTREAM_TIMEOUT' : 'UPSTREAM_UNAVAILABLE',
      instance,
      requestId,
    );
  }

  // `location` is not relayed (it would expose the internal API address), so a redirect
  // could not be followed by the browser: report it as a gateway error instead.
  if (response.status >= 300 && response.status < 400 && response.status !== 304) {
    await response.body?.cancel();
    return problemResponse('UPSTREAM_UNAVAILABLE', instance, requestId);
  }

  const responseHeaders = filterHeaders(response.headers, RETURNED_RESPONSE_HEADERS);
  if (!responseHeaders.has('x-request-id')) {
    responseHeaders.set('x-request-id', requestId);
  }
  return new Response(request.method === 'HEAD' ? null : response.body, {
    status: response.status,
    headers: responseHeaders,
  });
}
