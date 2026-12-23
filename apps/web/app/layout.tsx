import type { Metadata } from 'next';
import type { ReactNode } from 'react';

import { SiteFooter } from '@/components/site-footer';
import { SiteHeader } from '@/components/site-header';
import { SkipLink } from '@/components/skip-link';

import { Providers } from './providers';
import './globals.css';

export const metadata: Metadata = {
  title: 'Futverso',
  description:
    'Futverso: análise, comparação de campanhas históricas e simulação do futebol brasileiro.',
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="pt-BR">
      <body className="flex min-h-screen flex-col bg-slate-50 font-sans text-slate-900 antialiased">
        <SkipLink />
        <SiteHeader />
        <Providers>
          <main id="conteudo" tabIndex={-1} className="flex-1 focus:outline-none">
            {children}
          </main>
        </Providers>
        <SiteFooter />
      </body>
    </html>
  );
}
