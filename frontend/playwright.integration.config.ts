import { defineConfig } from '@playwright/test'

const prefix = process.env.E2E_PREFIX || ''
const port = prefix ? 4175 : 4174
export default defineConfig({
  testDir: './e2e',
  testMatch: 'real-backend.spec.ts',
  workers: 1,
  use: { baseURL: `http://127.0.0.1:${port}`, trace: 'retain-on-failure' },
  webServer: {
    command: '.venv/bin/python -m tests.e2e_server',
    cwd: '../backend',
    env: { E2E_PORT: String(port), PW_BASE_PATH: prefix },
    url: `http://127.0.0.1:${port}${prefix}/api/v1/readyz`,
    reuseExistingServer: false,
  },
})
