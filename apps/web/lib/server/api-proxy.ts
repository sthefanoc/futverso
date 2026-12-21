// Same-origin, read-only proxy from the web app to the FastAPI service.
//
// Transport only: it maps an allowlist of paths, filters headers in both directions and
// turns transport failures into Problem Details. It holds no business rules (ADR-004).

export const PROXY_TIMEOUT_MS = 5000;
/** Upstream bodies are buffered; anything larger is refused (502). */
export const PROXY_MAX_BODY_BYTES = 1024 * 1024;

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
// Only JSON is relayed: anything else (e.g. text/html) could run on the web origin.
const ALLOWED_CONTENT_TYPES = new Set(['application/json', 'application/problem+json']);
// Proxied API responses are data, never documents: lock them down even if opened directly.
const PROXIED_RESPONSE_HEADERS: Record<string, string> = {
  'content-security-policy': "default-src 'none'; frame-ancestors 'none'; sandbox",
  'x-content-type-options': 'nosniff',
};
const NULL_BODY_STATUSES = new Set([204, 205, 304]);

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
      ...PROXIED_RESPONSE_HEADERS,
      ...extraHeaders,
    },
  });
}

export interface ProxyOptions {
  apiBase: URL | null;
  fetchImpl?: typeof fetch;
  timeoutMs?: number;
  maxBodyBytes?: number;
}

class BodyTooLargeError extends Error {}

/** Reads the whole body, failing once it exceeds `limit` bytes. */
async function readBody(
  body: ReadableStream<Uint8Array>,
  limit: number,
): Promise<Uint8Array<ArrayBuffer>> {
  const reader = body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      size += value.byteLength;
      if (size > limit) {
        throw new BodyTooLargeError();
      }
      chunks.push(value);
    }
  } finally {
    // Stop the upstream transfer early on any failure; no-op once fully read.
    reader.cancel().catch(() => undefined);
  }
  const result = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    result.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return result;
}

function isTimeout(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'TimeoutError';
}

function mediaType(contentType: string | null): string {
  return (contentType ?? '').replace(/;.*$/s, '').trim().toLowerCase();
}

/** Forwards an allowlisted read request to the API and relays the response. */
export async function proxyRequest(request: Request, options: ProxyOptions): Promise<Response> {
  const {
    apiBase,
    fetchImpl = fetch,
    timeoutMs = PROXY_TIMEOUT_MS,
    maxBodyBytes = PROXY_MAX_BODY_BYTES,
  } = options;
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
  // The FastAPI routes under /api/v1 are GET-only (HEAD there would be a 405 upstream);
  // HEAD is supported for the health probes only.
  if (request.method === 'HEAD' && !upstream.pathname.startsWith('/health/')) {
    return problemResponse('METHOD_NOT_ALLOWED', instance, requestId, { allow: 'GET' });
  }

  const headers = filterHeaders(request.headers, FORWARDED_REQUEST_HEADERS);
  headers.set('x-request-id', requestId);

  // One deadline for the whole exchange: headers and body. A timeout anywhere is a 504.
  const signal = AbortSignal.timeout(timeoutMs);
  let response: Response;
  let body: Uint8Array<ArrayBuffer> | null = null;
  try {
    response = await fetchImpl(upstream, {
      method: request.method,
      headers,
      cache: 'no-store',
      redirect: 'manual',
      signal,
    });
    // `location` is not relayed (it would expose the internal API address), so a redirect
    // could not be followed by the browser: report it as a gateway error instead.
    if (response.status >= 300 && response.status < 400 && response.status !== 304) {
      await response.body?.cancel();
      return problemResponse('UPSTREAM_UNAVAILABLE', instance, requestId);
    }
    const hasBody = request.method !== 'HEAD' && !NULL_BODY_STATUSES.has(response.status);
    if (hasBody && !ALLOWED_CONTENT_TYPES.has(mediaType(response.headers.get('content-type')))) {
      await response.body?.cancel();
      return problemResponse('UPSTREAM_UNAVAILABLE', instance, requestId);
    }
    if (hasBody && response.body !== null) {
      body = await readBody(response.body, maxBodyBytes);
    }
  } catch (error) {
    if (error instanceof BodyTooLargeError) {
      return problemResponse('UPSTREAM_UNAVAILABLE', instance, requestId);
    }
    return problemResponse(
      isTimeout(error) || signal.aborted ? 'UPSTREAM_TIMEOUT' : 'UPSTREAM_UNAVAILABLE',
      instance,
      requestId,
    );
  }

  const responseHeaders = filterHeaders(response.headers, RETURNED_RESPONSE_HEADERS);
  if (!responseHeaders.has('x-request-id')) {
    responseHeaders.set('x-request-id', requestId);
  }
  for (const [name, value] of Object.entries(PROXIED_RESPONSE_HEADERS)) {
    responseHeaders.set(name, value);
  }
  return new Response(body, { status: response.status, headers: responseHeaders });
}
