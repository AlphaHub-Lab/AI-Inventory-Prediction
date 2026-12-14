/// <reference types="vitest" />
import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.')
  const runtimeEnv = (globalThis as typeof globalThis & { process?: { env?: Record<string, string | undefined> } }).process?.env || {}
  const backendTarget = env.BACKEND_URL || runtimeEnv.BACKEND_URL || env.VITE_API_URL || runtimeEnv.VITE_API_URL || 'http://127.0.0.1:8000'
  const apiProxy = {
    '/api': { target: backendTarget, changeOrigin: true },
    '/health': { target: backendTarget, changeOrigin: true },
  }

  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: apiProxy,
    },
    preview: { proxy: apiProxy },
    test: {
      environment: 'jsdom',
      setupFiles: './src/test-setup.ts',
      include: ['src/**/*.test.{ts,tsx}']
    }
  } as any
})
