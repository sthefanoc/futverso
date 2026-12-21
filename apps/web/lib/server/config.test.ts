// @vitest-environment node
import { describe, expect, it } from 'vitest';

import { DEVELOPMENT_API_URL, parseApiBaseUrl } from './config';

describe('parseApiBaseUrl', () => {
  it('accepts an http origin', () => {
    expect(parseApiBaseUrl('http://api:8000', 'production')?.href).toBe('http://api:8000/');
  });

  it('accepts an https origin with a trailing slash', () => {
    expect(parseApiBaseUrl('https://api.example.test/', 'production')?.origin).toBe(
      'https://api.example.test',
    );
  });

  it('falls back to the local API in development only', () => {
    expect(parseApiBaseUrl(undefined, 'development')?.href).toBe(`${DEVELOPMENT_API_URL}/`);
    expect(parseApiBaseUrl('', 'production')).toBeNull();
    expect(parseApiBaseUrl(undefined, 'test')).toBeNull();
  });

  it.each([
    ['a relative value', 'api:8000'],
    ['a non-http scheme', 'ftp://api:8000'],
    ['credentials', 'http://user:pass@api:8000'],
    ['a path', 'http://api:8000/v1'],
    ['a query', 'http://api:8000/?x=1'],
    ['a fragment', 'http://api:8000/#x'],
    ['garbage', 'not a url'],
  ])('rejects %s', (_label, value) => {
    expect(parseApiBaseUrl(value, 'development')).toBeNull();
  });
});
