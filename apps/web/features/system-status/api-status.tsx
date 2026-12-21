'use client';

import type { ApiClient } from '@futverso/api-client';

import { useApiReadiness, type ReadinessKind } from './use-api-readiness';

const timeFormatter = new Intl.DateTimeFormat('pt-BR', {
  timeZone: 'America/Sao_Paulo',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
});

const MESSAGES: Record<ReadinessKind, { title: string; description: string }> = {
  ready: {
    title: 'API disponível',
    description: 'A API respondeu e o banco de dados está acessível.',
  },
  not_ready: {
    title: 'API no ar, mas o banco de dados não respondeu',
    description: 'A API está em execução, mas ainda não consegue atender consultas.',
  },
  unreachable: {
    title: 'Não foi possível contatar a API',
    description: 'Verifique se a API está em execução e tente novamente.',
  },
};

const STYLES: Record<ReadinessKind, string> = {
  ready: 'border-emerald-700 bg-emerald-50 text-emerald-900',
  not_ready: 'border-amber-700 bg-amber-50 text-amber-900',
  unreachable: 'border-red-700 bg-red-50 text-red-900',
};

function StatusIcon({ kind }: { kind: ReadinessKind }) {
  const path =
    kind === 'ready'
      ? 'M5 13l4 4L19 7'
      : kind === 'not_ready'
        ? 'M12 8v5m0 4h.01'
        : 'M6 6l12 12M18 6L6 18';
  return (
    <svg
      aria-hidden="true"
      className="size-5 shrink-0"
      fill="none"
      stroke="currentColor"
      strokeWidth={2.5}
      viewBox="0 0 24 24"
    >
      <path d={path} strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function ApiStatus({ client }: { client?: ApiClient }) {
  const { data, isFetching, refetch } = useApiReadiness(client);

  return (
    <div role="status" aria-live="polite" className="min-h-28">
      {data === undefined ? (
        <p className="flex items-center gap-2 text-slate-700">
          <span
            aria-hidden="true"
            className="size-4 rounded-full border-2 border-slate-400 border-t-transparent motion-safe:animate-spin"
          />
          Verificando a API…
        </p>
      ) : (
        <div className={`rounded-lg border-l-4 p-4 ${STYLES[data.kind]}`}>
          <p className="flex items-center gap-2 font-semibold">
            <StatusIcon kind={data.kind} />
            {MESSAGES[data.kind].title}
          </p>
          <p className="mt-1 text-sm">{MESSAGES[data.kind].description}</p>
          <p className="mt-2 text-sm">
            Última verificação: {timeFormatter.format(data.checkedAt)} (horário de Brasília)
          </p>
          {data.requestId ? (
            <p className="mt-1 text-sm">
              Código de referência: <code className="font-mono">{data.requestId}</code>
            </p>
          ) : null}
          {data.kind !== 'ready' ? (
            <button
              type="button"
              onClick={() => void refetch()}
              disabled={isFetching}
              aria-busy={isFetching}
              className="mt-3 rounded-md bg-slate-900 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900 disabled:cursor-not-allowed disabled:opacity-70"
            >
              {isFetching ? 'Verificando…' : 'Tentar novamente'}
            </button>
          ) : null}
        </div>
      )}
    </div>
  );
}
