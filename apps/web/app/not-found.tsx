import Link from 'next/link';

export default function NotFound() {
  return (
    <div className="mx-auto max-w-4xl px-4 py-10 sm:px-6">
      <h1 className="text-3xl font-bold tracking-tight">Página não encontrada</h1>
      <p className="mt-4 text-slate-700">O endereço acessado não existe.</p>
      <p className="mt-4">
        <Link
          href="/"
          className="font-medium underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
        >
          Voltar para a página inicial
        </Link>
      </p>
    </div>
  );
}
