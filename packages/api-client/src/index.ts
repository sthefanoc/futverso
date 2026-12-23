import createClient, { type Client, type ClientOptions, type Middleware } from 'openapi-fetch';

import type { components, operations, paths } from './schema.gen';

export type { components, operations, paths };
export type { Middleware };

/** RFC 9457 Problem Details as returned by the API (application/problem+json). */
export type ProblemDetails = components['schemas']['ProblemDetails'];

export type ApiClient = Client<paths>;

/** Narrows an unknown error body to the API's Problem Details shape. */
export function isProblemDetails(value: unknown): value is ProblemDetails {
  if (typeof value !== 'object' || value === null) {
    return false;
  }
  const candidate = value as Record<string, unknown>;
  return (
    typeof candidate.title === 'string' &&
    typeof candidate.status === 'number' &&
    typeof candidate.detail === 'string' &&
    typeof candidate.instance === 'string' &&
    typeof candidate.code === 'string' &&
    typeof candidate.request_id === 'string'
  );
}

/** Creates a typed client whose paths and payloads come from the generated OpenAPI types. */
export function createApiClient(options: ClientOptions = {}): ApiClient {
  return createClient<paths>(options);
}
