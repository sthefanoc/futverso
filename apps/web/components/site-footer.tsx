export function SiteFooter() {
  return (
    <footer className="border-t border-slate-200 bg-white">
      <div className="mx-auto max-w-4xl px-4 py-6 text-sm text-slate-700 sm:px-6">
        <p>Ainda não há dados reais de futebol publicados nesta versão.</p>
        <p className="mt-1">
          Código-fonte no{' '}
          <a
            href="https://github.com/sthefanoc/futverso"
            className="font-medium text-slate-900 underline underline-offset-2 hover:text-slate-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
          >
            GitHub
          </a>
          .
        </p>
      </div>
    </footer>
  );
}
