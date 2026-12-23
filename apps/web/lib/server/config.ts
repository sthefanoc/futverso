/** Local development default: the API started with `make dev-api` or `make dev`. */
export const DEVELOPMENT_API_URL = 'http://127.0.0.1:8000';

/**
 * Parses API_INTERNAL_URL, the server-only address of the FastAPI service.
 *
 * Only an origin is accepted (http or https, no credentials, path, query or fragment),
 * so the proxy can never be pointed at an arbitrary path. Returns null when the value is
 * missing or invalid; development falls back to the local API.
 */
export function parseApiBaseUrl(
  value: string | undefined,
  nodeEnv: string | undefined,
): URL | null {
  const raw = value?.trim() ? value.trim() : nodeEnv === 'development' ? DEVELOPMENT_API_URL : '';
  if (!raw) {
    return null;
  }
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  const isHttp = url.protocol === 'http:' || url.protocol === 'https:';
  const hasCredentials = url.username !== '' || url.password !== '';
  const isOriginOnly = url.pathname === '/' && url.search === '' && url.hash === '';
  return isHttp && !hasCredentials && isOriginOnly ? url : null;
}
