import { defineConfig, devices } from '@playwright/test';

const STUB_PORT = 18080;
const WEB_PORT = 3100;

export default defineConfig({
  testDir: './tests/e2e',
  fullyParallel: false,
  // The stub API holds global state switched by the tests.
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  // No retries anywhere: a flaky test must fail the run, not pass on a second attempt.
  retries: 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: `http://127.0.0.1:${WEB_PORT}`,
    trace: 'retain-on-failure',
    launchOptions: {
      // Lets a preinstalled Chromium be used instead of `playwright install`.
      executablePath: process.env.PW_CHROMIUM_EXECUTABLE || undefined,
    },
  },
  projects: [
    {
      name: 'desktop',
      use: {
        ...devices['Desktop Chrome'],
        viewport: { width: 1280, height: 800 },
        deviceScaleFactor: 1,
      },
    },
    {
      name: 'mobile',
      use: {
        ...devices['Desktop Chrome'],
        viewport: { width: 360, height: 740 },
        deviceScaleFactor: 1,
        isMobile: true,
        hasTouch: true,
      },
    },
  ],
  webServer: [
    {
      command: 'node tests/e2e/stub-api.mjs',
      url: `http://127.0.0.1:${STUB_PORT}/__health`,
      env: { STUB_API_PORT: String(STUB_PORT) },
      reuseExistingServer: false,
    },
    {
      // Runs the production build (`next build` must have run first).
      command: `pnpm exec next start --hostname 127.0.0.1 --port ${WEB_PORT}`,
      url: `http://127.0.0.1:${WEB_PORT}/`,
      env: {
        API_INTERNAL_URL: `http://127.0.0.1:${STUB_PORT}`,
        NEXT_TELEMETRY_DISABLED: '1',
      },
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
