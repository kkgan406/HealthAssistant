import { existsSync } from 'node:fs'
import { defineConfig } from '@playwright/test'

const systemChrome = process.platform === 'win32'
  ? 'C:/Program Files/Google/Chrome/Application/chrome.exe'
  : '/usr/bin/chromium'
const browser = process.env.HEALTHASSIST_BROWSER_PATH
  || (existsSync(systemChrome) ? systemChrome : undefined)
const port = process.env.HEALTHASSIST_BROWSER_PORT || '5175'

export default defineConfig({
  testDir: './tests/e2e/browser',
  globalSetup: './tests/e2e/browser/setup.ts',
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    launchOptions: { executablePath: browser },
  },
})
