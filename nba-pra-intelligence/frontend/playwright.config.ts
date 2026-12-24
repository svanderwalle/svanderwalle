import { defineConfig, devices } from '@playwright/test'

// Starts the real app in demo mode on its own port and data folder. Build the frontend first.
const python = process.env.PYTHON ?? (process.platform === 'win32' ? '..\\.venv\\Scripts\\python.exe' : '../.venv/bin/python')

export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  workers: 4,
  timeout: 20_000,
  use: { baseURL: 'http://localhost:8021' },
  projects: [
    { name: 'desktop', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } } },
    { name: 'phone', use: { ...devices['Pixel 7'] } },
  ],
  webServer: {
    command: `${python} -m app.cli serve`, cwd: '../backend', url: 'http://localhost:8021/api/health', timeout: 180_000, reuseExistingServer: true,
    env: { APP_MODE: 'demo', APP_PORT: '8021', APP_BIND_HOST: '127.0.0.1', APP_DATA_DIR: './data/e2e', APP_ACCESS_TOKEN: '' },
  },
})
