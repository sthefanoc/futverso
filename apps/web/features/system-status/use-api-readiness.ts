'use client';

import { isProblemDetails, type ApiClient } from '@futverso/api-client';
import { useQuery } from '@tanstack/react-query';

import { createBrowserApiClient } from '@/lib/api/browser-client';

export type ReadinessKind = 'ready' | 'not_ready' | 'unreachable';

export interface Readiness {
  kind: ReadinessKind;
  checkedAt: Date;
  /** Reference shown to the user when the proxy or API returned a Problem Details body. */
  requestId?: string;
}

function isNotReadyBody(value: unknown): boolean {
  return (
    typeof value === 'object' &&
    value !== null &&
    (value as Record<string, unknown>).status === 'not_ready'
  );
}

/** Calls GET /health/ready and maps every outcome to a readiness state; never throws. */
export async function checkReadiness(client: ApiClient, signal?: AbortSignal): Promise<Readiness> {
  const checkedAt = new Date();
  try {
    const { data, error, response } = await client.GET('/health/ready', { signal });
    if (response.ok && data?.status === 'ready') {
      return { kind: 'ready', checkedAt };
    }
    if (response.status === 503 && isNotReadyBody(error)) {
      return { kind: 'not_ready', checkedAt };
    }
    // The proxy's own failures (502/504) are Problem Details, which the OpenAPI document
    // does not declare for this route, so the error body is inspected as unknown.
    const body: unknown = error;
    return isProblemDetails(body)
      ? { kind: 'unreachable', checkedAt, requestId: body.request_id }
      : { kind: 'unreachable', checkedAt };
  } catch {
    // Network failure or a body that is not JSON.
    return { kind: 'unreachable', checkedAt };
  }
}

export function useApiReadiness(client?: ApiClient) {
  return useQuery({
    queryKey: ['system', 'readiness'],
    queryFn: ({ signal }) => checkReadiness(client ?? createBrowserApiClient(), signal),
  });
}
