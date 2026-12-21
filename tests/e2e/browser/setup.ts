import { createServer } from 'vite'
import type { FullConfig } from '@playwright/test'

export default async function setup(config: FullConfig) {
  const baseURL = config.projects[0]?.use.baseURL
  if (!baseURL) throw new Error('A loopback test URL is required')
  const origin = new URL(baseURL)
  const server = await createServer({
    server: { host: origin.hostname, port: Number(origin.port), strictPort: true },
  })
  try {
    await server.listen()
  } catch (error) {
    await server.close()
    throw error
  }
  return () => server.close()
}
