import { defineConfig, devices } from '@playwright/test'

// Unset CI variables are usually injected as empty strings, which would win over
// the local defaults below and produce "Cannot navigate to invalid URL".
const configuredBaseUrl =
  process.env.PLAYWRIGHT_BASE_URL?.trim() ||
  process.env.PLATFORM_E2E_BASE_URL?.trim() ||
  ''

export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: configuredBaseUrl || 'http://127.0.0.1:4173',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'desktop-chromium',
      use: {
        ...devices['Desktop Chrome'],
        viewport: { width: 1440, height: 900 },
      },
    },
    {
      name: 'tablet-chromium',
      use: {
        ...devices['Desktop Chrome'],
        viewport: { width: 768, height: 1024 },
      },
    },
    {
      name: 'mobile-chromium',
      use: {
        ...devices['Pixel 7'],
      },
    },
  ],
  ...(configuredBaseUrl
    ? {}
    : {
        webServer: {
          command: 'pnpm dev --host 127.0.0.1 --port 4173 --strictPort',
          url: 'http://127.0.0.1:4173',
          reuseExistingServer: !process.env.CI,
          timeout: 30_000,
        },
      }),
})
