import AxeBuilder from '@axe-core/playwright';
import { expect, test, type APIRequestContext } from '@playwright/test';

const STUB = 'http://127.0.0.1:18080';

async function setStubMode(request: APIRequestContext, mode: 'ready' | 'not_ready' | 'down') {
  const response = await request.post(`${STUB}/__control?mode=${mode}`);
  expect(response.status()).toBe(204);
}

test.beforeEach(async ({ request }) => {
  await setStubMode(request, 'ready');
});

test('homepage is pt-BR, has one h1 and a working skip link', async ({ page }) => {
  await page.goto('/');
  await expect(page.locator('html')).toHaveAttribute('lang', 'pt-BR');
  await expect(page.locator('h1')).toHaveCount(1);

  await page.keyboard.press('Tab');
  const skip = page.getByRole('link', { name: 'Pular para o conteúdo' });
  await expect(skip).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.locator('main#conteudo')).toBeFocused();

  const overflows = await page.evaluate(
    () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
  );
  expect(overflows).toBe(false);
});

test('shows the API as ready through the same-origin proxy', async ({ page }) => {
  const proxied = page.waitForResponse((response) => response.url().endsWith('/api/health/ready'));
  await page.goto('/');
  expect((await proxied).status()).toBe(200);
  await expect(page.getByRole('status')).toContainText('API disponível');
});

test('shows not_ready on 503 and recovers after retry', async ({ page, request }) => {
  await setStubMode(request, 'not_ready');
  await page.goto('/');
  const status = page.getByRole('status');
  await expect(status).toContainText('API no ar, mas o banco de dados não respondeu');

  await setStubMode(request, 'ready');
  await status.getByRole('button', { name: 'Tentar novamente' }).click();
  await expect(status).toContainText('API disponível');
});

test('shows unreachable with a reference code when the API is down', async ({ page, request }) => {
  await setStubMode(request, 'down');
  await page.goto('/');
  const status = page.getByRole('status');
  await expect(status).toContainText('Não foi possível contatar a API');
  await expect(status).toContainText('Código de referência');
});

test('has no detectable WCAG 2.2 AA violations', async ({ page, request }) => {
  await setStubMode(request, 'not_ready');
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Tentar novamente' })).toBeVisible();
  const results = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .analyze();
  expect(results.violations).toEqual([]);
});

test('sends the baseline security headers', async ({ request }) => {
  const response = await request.get('/');
  const headers = response.headers();
  expect(headers['content-security-policy']).toContain("frame-ancestors 'none'");
  expect(headers['x-content-type-options']).toBe('nosniff');
  expect(headers['referrer-policy']).toBe('strict-origin-when-cross-origin');
  expect(headers['x-powered-by']).toBeUndefined();
});

test('proxy rejects writes and unknown paths with Problem Details', async ({ request }) => {
  const post = await request.post('/api/v1/version');
  expect(post.status()).toBe(405);
  expect(post.headers()['content-type']).toBe('application/problem+json');
  const unknown = await request.get('/api/openapi.json');
  expect(unknown.status()).toBe(404);
  expect((await unknown.json()) as { code: string }).toMatchObject({ code: 'NOT_FOUND' });
});

test('proxy locks down relayed responses and only relays JSON', async ({ request }) => {
  const ready = await request.get('/api/health/ready');
  expect(ready.status()).toBe(200);
  expect(ready.headers()['content-security-policy']).toBe(
    "default-src 'none'; frame-ancestors 'none'; sandbox",
  );
  expect(ready.headers()['x-content-type-options']).toBe('nosniff');
  const html = await request.get('/api/v1/html-probe');
  expect(html.status()).toBe(502);
  expect(html.headers()['content-type']).toBe('application/problem+json');
});

test('proxy supports HEAD only for the health probes', async ({ request }) => {
  expect((await request.head('/api/health/live')).status()).toBe(200);
  const head = await request.head('/api/v1/version');
  expect(head.status()).toBe(405);
  expect(head.headers()['allow']).toBe('GET');
});
