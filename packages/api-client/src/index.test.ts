import { describe, expect, expectTypeOf, it } from 'vitest';

import {
  type components,
  createApiClient,
  isProblemDetails,
  type paths,
  type ProblemDetails,
} from './index';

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

describe('catalog operations', () => {
  it('sends typed query parameters and returns a typed page', async () => {
    let requested = '';
    const page = {
      items: [
        {
          id: '00000000-0000-4000-8000-000000000001',
          slug: 'liga-ficticia',
          name: 'Liga Fictícia',
          country_code: 'ZZ',
          level: 1,
          category: 'league',
        },
      ],
      next_cursor: null,
      meta: { limit: 10 },
    };
    const client = createApiClient({
      baseUrl: 'http://api.test',
      fetch: (input: Request) => {
        requested = input.url;
        return Promise.resolve(jsonResponse(page, 200));
      },
    });
    const { data } = await client.GET('/api/v1/competitions', {
      params: { query: { country_code: 'ZZ', limit: 10 } },
    });
    expect(requested).toBe('http://api.test/api/v1/competitions?country_code=ZZ&limit=10');
    expect(data?.items[0]?.slug).toBe('liga-ficticia');
    expectTypeOf(data?.next_cursor).toEqualTypeOf<string | null | undefined>();
    expectTypeOf<NonNullable<typeof data>['items'][number]['category']>().toEqualTypeOf<
      'league' | 'cup' | 'super_cup' | 'state_championship' | 'other'
    >();
  });

  it('types the 400 cursor error as Problem Details', async () => {
    const client = createApiClient({
      baseUrl: 'http://api.test',
      fetch: () =>
        Promise.resolve(
          jsonResponse(
            { ...problem, status: 400, title: 'Bad Request', code: 'INVALID_CURSOR' },
            400,
            'application/problem+json',
          ),
        ),
    });
    const { error } = await client.GET('/api/v1/clubs', { params: { query: { cursor: 'x' } } });
    expect(isProblemDetails(error)).toBe(true);
  });
});

describe('stage and round operations', () => {
  const seasonId = '00000000-0000-4000-8000-000000000010';
  const stageId = '00000000-0000-4000-8000-000000000020';

  it('lists the stages of a season with typed effective rulesets', async () => {
    let requested = '';
    const page = {
      items: [
        {
          id: stageId,
          season_id: seasonId,
          slug: 'fase-de-grupos',
          name: 'Fase de grupos',
          type: 'group',
          sequence: 1,
          ruleset: { id: '00000000-0000-4000-8000-000000000030', version: 'grupos-v1' },
          ruleset_source: 'stage',
          groups: ['A', 'B'],
        },
      ],
      next_cursor: null,
      meta: { limit: 25 },
    };
    const client = createApiClient({
      baseUrl: 'http://api.test',
      fetch: (input: Request) => {
        requested = input.url;
        return Promise.resolve(jsonResponse(page, 200));
      },
    });
    const { data } = await client.GET('/api/v1/seasons/{season_id}/stages', {
      params: { path: { season_id: seasonId }, query: { type: 'group' } },
    });
    expect(requested).toBe(`http://api.test/api/v1/seasons/${seasonId}/stages?type=group`);
    expect(data?.items[0]?.groups).toEqual(['A', 'B']);
    expectTypeOf<NonNullable<typeof data>['items'][number]['ruleset_source']>().toEqualTypeOf<
      'season' | 'stage'
    >();
    expectTypeOf<NonNullable<typeof data>['items'][number]['type']>().toEqualTypeOf<
      'league' | 'group' | 'knockout' | 'playoff'
    >();
  });

  it('lists the rounds of a stage with a nullable official number', async () => {
    let requested = '';
    const client = createApiClient({
      baseUrl: 'http://api.test',
      fetch: (input: Request) => {
        requested = input.url;
        return Promise.resolve(
          jsonResponse({ items: [], next_cursor: null, meta: { limit: 5 } }, 200),
        );
      },
    });
    const { data } = await client.GET('/api/v1/stages/{stage_id}/rounds', {
      params: { path: { stage_id: stageId }, query: { limit: 5 } },
    });
    expect(requested).toBe(`http://api.test/api/v1/stages/${stageId}/rounds?limit=5`);
    expect(data?.items).toEqual([]);
    expectTypeOf<NonNullable<typeof data>['items'][number]['number']>().toEqualTypeOf<
      number | null
    >();
  });
});

describe('match operations', () => {
  const matchId = '00000000-0000-4000-8000-000000000040';
  const participation = (n: number) => `00000000-0000-4000-8000-00000000005${n}`;
  const club = (n: number) => `00000000-0000-4000-8000-00000000006${n}`;

  it('lists matches with the `from` filter and typed scores', async () => {
    let requested = '';
    const match = {
      id: matchId,
      season_id: '00000000-0000-4000-8000-000000000010',
      stage_id: '00000000-0000-4000-8000-000000000020',
      round_id: null,
      leg: null,
      home: { participation_id: participation(1), club_id: club(1) },
      away: { participation_id: participation(2), club_id: club(2) },
      status: 'finished',
      kickoff: { precision: 'exact', local_date: '2031-08-08', at: '2031-08-08T23:30:00Z' },
      venue_id: null,
      neutral_venue: false,
      score: { home: 1, away: 1 },
      extra_time: { home: 0, away: 0 },
      penalties: { home: 5, away: 4 },
      counted: true,
      revision: {
        version: 2,
        dataset_version: 7,
        observed_at: '2031-08-09T02:00:00Z',
        published_at: '2031-08-09T02:01:00Z',
      },
    };
    const client = createApiClient({
      baseUrl: 'http://api.test',
      fetch: (input: Request) => {
        requested = input.url;
        return Promise.resolve(
          jsonResponse(
            { items: [match], next_cursor: null, meta: { limit: 25, dataset_version: 7 } },
            200,
          ),
        );
      },
    });
    const { data } = await client.GET('/api/v1/matches', {
      params: { query: { from: '2031-08-01', status: 'finished' } },
    });
    expect(requested).toBe('http://api.test/api/v1/matches?from=2031-08-01&status=finished');
    expect(data?.items[0]?.penalties).toEqual({ home: 5, away: 4 });
    expect(data?.meta.dataset_version).toBe(7);
    type Item = NonNullable<typeof data>['items'][number];
    expectTypeOf<Item['kickoff']['precision']>().toEqualTypeOf<'exact' | 'date_only' | 'unknown'>();
    expectTypeOf<Item['score']>().toEqualTypeOf<components['schemas']['ScorePair'] | null>();
    expectTypeOf<NonNullable<typeof data>['meta']['dataset_version']>().toEqualTypeOf<
      number | null
    >();
  });

  it('types the 404 of a match as Problem Details', async () => {
    const notFound = { ...problem, status: 404, title: 'Not Found', code: 'NOT_FOUND' };
    const client = createApiClient({
      baseUrl: 'http://api.test',
      fetch: () => Promise.resolve(jsonResponse(notFound, 404, 'application/problem+json')),
    });
    const { data, error } = await client.GET('/api/v1/matches/{match_id}', {
      params: { path: { match_id: matchId } },
    });
    expect(data).toBeUndefined();
    expect(isProblemDetails(error)).toBe(true);
  });
});

describe('generated types', () => {
  it('describe the health and version operations', () => {
    expectTypeOf<paths['/health/ready']['get']>().not.toBeNever();
    expectTypeOf<paths['/api/v1/version']['get']>().not.toBeNever();
    expectTypeOf<paths['/api/v1/seasons/{season_id}']['get']>().not.toBeNever();
    expectTypeOf<
      components['schemas']['SeasonDetail']['ruleset']['config']['schema_version']
    >().toEqualTypeOf<1>();
    expectTypeOf<ProblemDetails['request_id']>().toEqualTypeOf<string>();
  });
});
