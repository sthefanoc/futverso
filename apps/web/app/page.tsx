import { ApiStatus } from '@/features/system-status/api-status';

const PLANNED = [
  {
    title: 'Comparador de campanhas históricas',
    description: 'Compare campanhas do Brasileirão rodada a rodada, com regras de cada edição.',
  },
  {
    title: 'Simulador do campeonato',
    description: 'Simule resultados e veja como a classificação muda, de forma reproduzível.',
  },
  {
    title: 'Previsões auditáveis',
    description: 'Probabilidades com histórico e metodologia abertos, sem promessa de acerto.',
  },
  {
    title: 'Jogos sociais sem apostas',
    description: 'Palpites e ligas entre amigos, sem dinheiro, prêmios ou moeda conversível.',
  },
  {
    title: 'Consultas com evidência',
    description: 'Perguntas em linguagem natural respondidas com dados calculados e rastreáveis.',
  },
  {
    title: 'Fantasy original',
    description: 'Um jogo de fantasy próprio, quando houver estatísticas individuais autorizadas.',
  },
];

export default function HomePage() {
  return (
    <div className="mx-auto max-w-4xl px-4 py-10 sm:px-6">
      <h1 className="text-3xl font-bold tracking-tight sm:text-4xl">
        Futverso: o futebol brasileiro em dados
      </h1>
      <p className="mt-4 max-w-2xl text-lg text-slate-700">
        Uma plataforma para acompanhar, analisar e vivenciar o futebol. O primeiro produto será um
        comparador de campanhas históricas e um simulador do Brasileirão.
      </p>

      <section aria-labelledby="planejado" className="mt-10">
        <h2 id="planejado" className="text-2xl font-semibold">
          O que está planejado
        </h2>
        <ul className="mt-4 grid gap-4 sm:grid-cols-2">
          {PLANNED.map((item) => (
            <li key={item.title} className="rounded-lg border border-slate-200 bg-white p-4">
              <h3 className="font-semibold">{item.title}</h3>
              <p className="mt-1 text-sm text-slate-700">{item.description}</p>
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="situacao" className="mt-10">
        <h2 id="situacao" className="text-2xl font-semibold">
          Situação atual
        </h2>
        <p className="mt-2 text-slate-700">
          Em construção: Etapa 01, fundação do projeto. Ainda não há dados reais publicados.
        </p>
      </section>

      <section aria-labelledby="status-api" className="mt-10">
        <h2 id="status-api" className="text-2xl font-semibold">
          Status da API
        </h2>
        <div className="mt-4 rounded-lg border border-slate-200 bg-white p-4">
          <ApiStatus />
          <noscript>
            <p className="text-slate-700">Ative o JavaScript para verificar o status da API.</p>
          </noscript>
        </div>
      </section>
    </div>
  );
}
