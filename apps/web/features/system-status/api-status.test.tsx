import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiStatus } from './api-status';

type Reply = { status: number; body: unknown; contentType?: string } | 'network-error' | 'text';

function stubFetch(...replies: Reply[]) {
  const queue = [...replies];
  const fetchMock = vi.fn<typeof fetch>(() => {
    const reply = queue.length > 1 ? queue.shift() : queue[0];
    if (reply === 'network-error' || reply === undefined) {
      return Promise.reject(new TypeError('Failed to fetch'));
    }
    if (reply === 'text') {
      return Promise.resolve(
        new Response('<html>oops</html>', {
          status: 200,
          headers: { 'content-type': 'text/html' },
        }),
      );
    }
    return Promise.resolve(
      new Response(JSON.stringify(reply.body), {
        status: reply.status,
        headers: { 'content-type': reply.contentType ?? 'application/json' },
      }),
    );
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function renderStatus() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <ApiStatus />
    </QueryClientProvider>,
  );
}

const READY: Reply = { status: 200, body: { status: 'ready' } };
const NOT_READY: Reply = { status: 503, body: { status: 'not_ready' } };
const PROBLEM: Reply = {
  status: 502,
  contentType: 'application/problem+json',
  body: {
    type: 'about:blank',
    title: 'Bad Gateway',
    status: 502,
    detail: 'The API could not be reached.',
    instance: '/api/health/ready',
    code: 'UPSTREAM_UNAVAILABLE',
    request_id: 'req-42',
  },
};

describe('ApiStatus', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-12-21T15:04:05Z'));
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('shows the loading state, then ready, inside a polite live region', async () => {
    const fetchMock = stubFetch(READY);
    renderStatus();

    const region = screen.getByRole('status');
    expect(region).toHaveAttribute('aria-live', 'polite');
    expect(screen.getByText('Verificando a API…')).toBeInTheDocument();

    expect(await screen.findByText('API disponível')).toBeInTheDocument();
    expect(screen.getByText(/Última verificação: 12:04:05 \(horário de Brasília\)/)).toBeVisible();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();

    const input = fetchMock.mock.calls[0]?.[0];
    expect(input instanceof Request ? new URL(input.url).pathname : '').toBe('/api/health/ready');
  });

  it('shows not_ready on 503 and recovers after retry', async () => {
    stubFetch(NOT_READY, READY);
    const user = userEvent.setup();
    renderStatus();

    expect(
      await screen.findByText('API no ar, mas o banco de dados não respondeu'),
    ).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Tentar novamente' }));
    expect(await screen.findByText('API disponível')).toBeInTheDocument();
  });

  it('shows unreachable on a network error and offers retry', async () => {
    stubFetch('network-error');
    renderStatus();
    expect(await screen.findByText('Não foi possível contatar a API')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Tentar novamente' })).toBeEnabled();
    expect(screen.queryByText(/Código de referência/)).not.toBeInTheDocument();
  });

  it('shows the reference code from a problem response', async () => {
    stubFetch(PROBLEM);
    renderStatus();
    expect(await screen.findByText('Não foi possível contatar a API')).toBeInTheDocument();
    expect(screen.getByText('req-42')).toBeInTheDocument();
  });

  it('treats an unexpected body as unreachable', async () => {
    stubFetch('text');
    renderStatus();
    expect(await screen.findByText('Não foi possível contatar a API')).toBeInTheDocument();
  });

  it('treats an unexpected status as unreachable', async () => {
    stubFetch({ status: 500, body: { detail: 'boom' } });
    renderStatus();
    expect(await screen.findByText('Não foi possível contatar a API')).toBeInTheDocument();
  });

  it('disables the retry button while a check is in flight', async () => {
    let release: (value: Response) => void = () => undefined;
    const fetchMock = vi.fn<typeof fetch>();
    fetchMock.mockImplementationOnce(() => Promise.reject(new TypeError('Failed to fetch')));
    fetchMock.mockImplementationOnce(
      () =>
        new Promise<Response>((resolve) => {
          release = resolve;
        }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();
    renderStatus();

    await user.click(await screen.findByRole('button', { name: 'Tentar novamente' }));
    const busy = await screen.findByRole('button', { name: 'Verificando…' });
    expect(busy).toBeDisabled();
    expect(busy).toHaveAttribute('aria-busy', 'true');

    release(
      new Response(JSON.stringify({ status: 'ready' }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      }),
    );
    await waitFor(() => expect(screen.getByText('API disponível')).toBeInTheDocument());
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
